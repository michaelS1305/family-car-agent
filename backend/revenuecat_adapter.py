"""Read-only RevenueCat V2 evidence. No account discovery by alias or writes.

Prepare immutable inputs inside the caller's short DB scope. Release the connection
before read(). An observation is not permission to apply it. Recheck ownership,
version and operation in the final Ledger transaction.
"""
import asyncio
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit, parse_qs
from uuid import UUID

import httpx

from billing_ledger import Source, Purchase, Snapshot, Conflict
from environment import resolve_environment

_HOST = 'https://api.revenuecat.com'
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_MAX_PAGES = 16
_MAX_BYTES = 512 * 1024
_DEADLINE = 12


class Unavailable(Exception):
    """Codes only. Caller schedules retries outside this adapter."""
    def __init__(self, code, retry_after=None):
        super().__init__(code)
        self.retry_after = retry_after


@dataclass(frozen=True, repr=False)
class Anchor:
    """Trusted existing receipt, or independently verified new purchase evidence."""
    source: Source
    transaction: str
    subscription: str | None = None


@dataclass(frozen=True, repr=False)
class Account:
    environment: str
    provider_user_id: UUID
    detached: bool
    anchors: tuple[Anchor, ...]


def account(ledger, provider_user_id):
    """Use only a trusted Ledger.identity result or an existing source's payer."""
    ledger._check()
    rows = ledger.conn.execute("""
        SELECT a.status,s.store_environment,s.store,s.chain_reference,
               s.provider_subscription_id,t.store_transaction_id
        FROM billing_accounts a
        LEFT JOIN billing_subscriptions s ON s.billing_account_id=a.id
            AND s.environment=a.environment
        LEFT JOIN LATERAL (
            SELECT store_transaction_id FROM billing_transactions
            WHERE subscription_id=s.id ORDER BY purchased_at DESC,id DESC LIMIT 1
        ) t ON true
        WHERE a.environment=%s AND a.provider='revenuecat' AND a.provider_user_id=%s
    """, (ledger.env, provider_user_id)).fetchall()
    if not rows or rows[0][0] not in ('active', 'detached'):
        raise Conflict()
    anchors = []
    for _, env, store, chain, ref, tx in rows:
        if chain:
            if not tx:
                raise Conflict()
            anchors.append(Anchor(Source(env, store, chain, provider_user_id), tx, ref))
    return Account(ledger.env, provider_user_id, rows[0][0] == 'detached', tuple(anchors))


@dataclass(frozen=True, repr=False)
class Observation:
    source: Source
    subscription: str
    purchases: tuple[Purchase, ...]
    snapshot: Snapshot | None
    historical_identity_differs: bool
    status: str
    renewal: str
    pending_payment: bool
    gives_access: bool
    period_end: datetime | None
    pending_product: UUID | None
    adjusted_transactions: tuple[tuple[str, datetime], ...]


def _require(condition, code='invalid_response'):
    if not condition:
        raise Unavailable(code)


def _id(value):
    _require(isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.:+~-]{0,254}', value))
    return value


def _time(value):
    _require(type(value) is int and 0 < value < 253402300800000)
    return _EPOCH + timedelta(milliseconds=value)


def _unique(pairs):
    obj = dict(pairs)
    _require(len(obj) == len(pairs))
    return obj


def _path(url, expected):
    parsed = urlsplit(url)
    _require(parsed.path == expected and not parsed.fragment and
             (url.startswith('/') and not parsed.netloc or url.startswith(_HOST + '/')))
    return parsed


class RevenueCat:
    """One deployment per process. Product mapping is scoped to this RC project."""
    def __init__(self, products, *, environ=None):
        env = os.environ if environ is None else environ
        self.env = resolve_environment(env)
        self.mode = 'sandbox' if self.env == 'development' else 'production'
        prefix = 'FCA_REVENUECAT_' + self.env.upper() + '_'
        self.project = _id(env.get(prefix + 'PROJECT_ID'))
        self._key = env.get(prefix + 'V2_SECRET', '')
        _require(re.fullmatch('[!-~]{16,512}', self._key), 'configuration')
        other = 'PRODUCTION' if self.env == 'development' else 'DEVELOPMENT'
        _require(self.project != env.get(f'FCA_REVENUECAT_{other}_PROJECT_ID')
                 and self._key != env.get(f'FCA_REVENUECAT_{other}_V2_SECRET'), 'configuration')
        # RC product id -> (store, store_product_id, Google base plan).
        # Keep the DB authoritative for plan/capacity and local product UUID.
        self.products = {}
        self.by_store = {}
        for ref, store, sku, base, product in products:
            _require(store in ('app_store', 'play_store') and isinstance(product, UUID)
                     and (base is None if store == 'app_store' else bool(base)), 'catalog')
            _require(ref not in self.products and (store, sku) not in self.by_store, 'ambiguous_catalog')
            self.products[_id(ref)] = (store, product)
            for name in (sku, sku + ':' + base) if base else (sku,):
                _require((store, name) not in self.by_store, 'ambiguous_catalog')
                self.by_store[store, name] = product

    @classmethod
    def from_catalog(cls, ledger, *, environ=None):
        env = os.environ if environ is None else environ
        _require(resolve_environment(env) == ledger.env, 'scope')
        ledger._check()
        # Environment-specific, non-secret map keyed by the local product UUID.
        try:
            refs = json.loads(env.get('FCA_REVENUECAT_' + ledger.env.upper() + '_PRODUCT_IDS', '{}'),
                              object_pairs_hook=_unique)
        except (ValueError, RecursionError):
            raise Unavailable('catalog') from None
        _require(isinstance(refs, dict) and refs, 'catalog')
        rows = ledger.conn.execute("""
            SELECT store,store_product_id,base_plan_id,id FROM billing_products
            WHERE environment=%s AND store_environment=%s
        """, (ledger.env, 'sandbox' if ledger.env == 'development' else 'production')).fetchall()
        products = [(refs[str(p)], s, sku, base, p) for s, sku, base, p in rows if str(p) in refs]
        _require(len(products) == len(refs), 'catalog')
        return cls(products, environ=env)

    async def _page(self, transport, path, params):
        # Direct HTTPX transport avoids URL logging, redirects, ambient proxies and cookies.
        req = httpx.Request('GET', _HOST + path, params=params,
                            headers={'Authorization': 'Bearer ' + self._key,
                                     'Accept': 'application/json', 'Accept-Encoding': 'identity'},
                            extensions={'timeout': dict(connect=3., read=4., write=3., pool=1.)})
        response = await transport.handle_async_request(req)
        try:
            status = response.status_code
            if status == 429:
                delay = response.headers.get('Retry-After', '')
                raise Unavailable('rate_limit', int(delay) if re.fullmatch('[0-9]{1,9}', delay) else None)
            if status != 200:
                raise Unavailable('retry' if status in (408, 423) or status >= 500 else 'rejected')
            _require(response.headers.get('content-encoding', 'identity') == 'identity')
            data = bytearray()
            if response.is_stream_consumed:  # in-memory transport
                data.extend(response.content)
            else:
                async for chunk in response.aiter_raw():
                    _require(len(data) + len(chunk) <= _MAX_BYTES, 'limit')
                    data.extend(chunk)
            _require(len(data) <= _MAX_BYTES, 'limit')
            return json.loads(data, object_pairs_hook=_unique)
        finally:
            await response.aclose()

    async def _list(self, transport, suffix, budget, **filters):
        path = '/v2/projects/' + self.project + suffix
        params = dict(filters, limit='100')
        items = {}
        while True:
            _require(next(budget, None) is not None, 'limit')
            page = await self._page(transport, path, params)
            _require(page['object'] == 'list' and isinstance(page['items'], list)
                     and len(page['items']) <= 100)
            _path(page['url'], path)
            for item in page['items']:
                key = _id(item['id'])
                _require(key not in items, 'duplicate')
                items[key] = item
            link = page.get('next_page')
            if link is None:
                return items.values()
            _require(isinstance(link, str) and page['items'])
            url = _path(link, path)
            query = parse_qs(url.query, keep_blank_values=True, strict_parsing=True, max_num_fields=5)
            _require(query.pop('starting_after') == [key]
                     and all(k in params and v == [params[k]] for k, v in query.items()))
            params['starting_after'] = key  # never follow a provider URL

    async def read(self, owner, *, verified_new=(), transport=None, target=None, purchase=None):
        """All or error. verified_new must never come from a client, alias or transfer."""
        try:
            async with asyncio.timeout(_DEADLINE):
                async with (transport or httpx.AsyncHTTPTransport(trust_env=False, retries=0)) as http:
                    return await self._read(owner, verified_new, http, target, purchase)
        except (TimeoutError, httpx.TimeoutException):
            failure = 'timeout'
        except httpx.HTTPError:
            failure = 'transport'
        except (TypeError, ValueError, KeyError, AttributeError, OverflowError, RecursionError):
            failure = 'invalid_response'
        raise Unavailable(failure)

    async def _read(self, owner, verified_new, http, target, purchase):
        _require(owner.environment == self.env and isinstance(owner.provider_user_id, UUID)
                 and not (owner.detached and verified_new), 'scope')
        payer = str(owner.provider_user_id)
        anchors = owner.anchors + tuple(verified_new)
        if purchase:
            # Only a backend-created, still open intent can request discovery.
            _require(not owner.detached and not verified_new and not target, 'scope')
            store_filter, product_filter, created = purchase
            _require((store_filter,product_filter) in self.products.values(), 'catalog')
        # Narrow history only for an already pinned provider subscription.
        # The entire customer listing is still paginated and scope checked.
        if target is not None:
            _require(target in owner.anchors and target.subscription, 'scope')
            anchors = (target,)
        _require(all(a.source.provider_user_id == owner.provider_user_id and
                     a.source.store_environment == self.mode and a.source.chain.strip()
                     for a in anchors), 'scope')
        budget = iter(range(_MAX_PAGES))
        subs = await self._list(http, f'/customers/{payer}/subscriptions', budget, environment=self.mode)
        observations, used, seen = [], set(), set()
        for sub in subs:
            store, ref = sub['store'], sub['id']
            _require(sub['object'] == 'subscription' and sub['environment'] == self.mode
                     and sub['customer_id'] == payer and sub['ownership'] == 'purchased', 'scope')
            _require(sub.get('project_id', self.project) == self.project, 'scope')
            if target is not None and ref != target.subscription:
                continue
            if purchase and (store != store_filter or any(a.subscription==ref for a in anchors)):
                continue
            _require(isinstance(sub['original_customer_id'], str) and sub['original_customer_id'])
            _require(sub['product_id'] in self.products, 'catalog')
            expected_store, product = self.products[sub['product_id']]
            _require(store == expected_store, 'scope')
            txs = await self._list(http, f'/subscriptions/{ref}/transactions', budget)
            if purchase:
                _require(sub['original_customer_id']==payer and txs, 'ownership')
                first = min(txs,key=lambda t:_time(t['purchased_at']))
                start = _time(first['purchased_at'])
                _require(start >= created and start == _time(sub['starts_at'])
                         and sum(_time(t['purchased_at'])==start for t in txs)==1
                         and not observations and product==product_filter
                         and not any(a.source.store==store and (a.source.chain==first['id']
                             or any(t['id']==a.transaction for t in txs)) for a in anchors), 'chain')
                source = Source(self.mode,store,first['id'],owner.provider_user_id)
                obs = self._normalize(sub,txs,source,product)
                _require(obs.purchases[0].product_id==product_filter, 'catalog')
                observations.append(obs)
                continue
            matches = [a for a in anchors if a.source.store == store and
                       any(t['id'] == a.transaction for t in txs)]
            _require(len(matches) == 1, 'ownership')
            anchor = matches[0]
            _require(anchor.source not in used and anchor.subscription in (None, ref), 'chain')
            used.add(anchor.source)
            _require(not any((store, t['id']) in seen for t in txs), 'duplicate')
            seen.update((store, t['id']) for t in txs)
            observations.append(self._normalize(sub, txs, anchor.source, product))
        if not purchase:
            _require(len(used) == len(anchors), 'incomplete')
        return tuple(observations)

    def _normalize(self, sub, txs, source, product):
        now = datetime.now(timezone.utc)
        purchases, adjusted = [], []
        for tx in txs:
            _require(tx['object'] == 'subscription_transaction')
            _require(tx.get('subscription_id', sub['id']) == sub['id']
                     and tx.get('environment', self.mode) == self.mode
                     and tx.get('store', source.store) == source.store
                     and tx.get('customer_id', sub['customer_id']) == sub['customer_id']
                     and tx.get('project_id', self.project) == self.project, 'scope')
            sku = (source.store, tx['product_store_identifier'])
            _require(sku in self.by_store, 'catalog')
            start, end = _time(tx['purchased_at']), _time(tx['expiration_date'])
            _require(start <= now and end > start)
            effective = _time(tx['effective_expiration_date'])
            _require(effective >= start)
            if effective != end:
                adjusted.append((tx['id'], effective))
            purchases.append(Purchase(tx['id'], self.by_store[sku], start, end, now, source.chain))
        purchases.sort(key=lambda p: (p.purchased_at, p.transaction))
        last = purchases[-1]
        _require(last.transaction == sub['store_subscription_identifier'] and last.product_id == product
                 and last.purchased_at == _time(sub['current_period_starts_at'])
                 and purchases[0].purchased_at == _time(sub['starts_at']), 'incomplete')
        status, renewal = sub['status'], sub['auto_renewal_status']
        _require(type(sub['gives_access']) is bool and type(sub['pending_payment']) is bool
                 and _id(status) and _id(renewal))
        until = sub['current_period_ends_at']
        until = _time(until) if until is not None else None
        changes = sub.get('pending_changes')
        pending_product = None
        if changes is not None:
            _require(isinstance(changes, dict))
            if 'product' in changes:
                target = changes['product']['id']
                _require(target in self.products and self.products[target][0] == source.store, 'catalog')
                pending_product = self.products[target][1]
        snapshot = None
        # Never infer grace, revocation, future changes or access from an ambiguous response.
        if (status in ('active', 'expired') and not sub['pending_payment'] and until
                and sub['gives_access'] == (status == 'active') == (until > now)
                and until == last.expires_at and sub['ends_at'] == sub['current_period_ends_at']
                and not changes
                and renewal in ('will_renew', 'will_not_renew')
                and last.transaction not in dict(adjusted)):
            snapshot = Snapshot(product, status, 'renewing' if renewal == 'will_renew' else 'cancelled',
                                until, now)
        return Observation(source, sub['id'], tuple(purchases), snapshot,
                           sub['original_customer_id'] != sub['customer_id'], status,
                           renewal, sub['pending_payment'], sub['gives_access'], until,
                           pending_product, tuple(adjusted))
