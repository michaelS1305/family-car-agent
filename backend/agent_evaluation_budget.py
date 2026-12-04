"""Offline evaluation preflight only. This module makes no provider calls.
Reserve worst-case spend durably before EACH future model round (including tool
rounds). Never refund an uncertain call. Rates/FX require a fresh owner-reviewed
quote; this is not a claim about current provider prices.
"""
from decimal import Decimal,ROUND_CEILING
from datetime import datetime,timedelta,timezone
import sqlite3

class EvaluationBudget:
    def __init__(self,path,*,environment,input_usd_per_million,output_usd_per_million,usd_ils,quoted_at):
        if environment!='development': raise ValueError('DEVELOPMENT_ONLY')
        now=datetime.now(timezone.utc)
        if quoted_at.utcoffset() is None or not now-timedelta(hours=24)<=quoted_at<=now: raise ValueError('FRESH_PRICE_REVIEW_REQUIRED')
        self.rates=tuple(Decimal(str(x)) for x in (input_usd_per_million,output_usd_per_million,usd_ils))
        if any(not x.is_finite() or x<=0 for x in self.rates):raise ValueError('INVALID_PRICE_QUOTE')
        self.conn=sqlite3.connect(path,isolation_level=None,timeout=5)
        self.conn.execute('PRAGMA synchronous=FULL')
        self.conn.execute('CREATE TABLE IF NOT EXISTS reserved(call_id TEXT PRIMARY KEY,micro_ils INTEGER NOT NULL CHECK(micro_ils>0))')
    def reserve(self,call_id,input_utf8_bytes,max_output_tokens):
        if not isinstance(call_id,str) or not 1<=len(call_id)<=80: raise ValueError('INVALID_CALL_ID')
        if type(input_utf8_bytes)!=int or type(max_output_tokens)!=int or input_utf8_bytes<1 or max_output_tokens<1:raise ValueError('INVALID_TOKEN_BOUND')
        # Byte count upper bound for text tokenization; all tool schemas/history
        # must be included. 2x safety factor; output includes thinking tokens.
        price=(input_utf8_bytes*self.rates[0]+max_output_tokens*self.rates[1])*self.rates[2]*2
        cost=int(price.to_integral_value(rounding=ROUND_CEILING))
        self.conn.execute('BEGIN IMMEDIATE')
        try:
            if self.conn.execute('SELECT 1 FROM reserved WHERE call_id=?',(call_id,)).fetchone():raise ValueError('CALL_ALREADY_RESERVED')
            spent=self.conn.execute('SELECT coalesce(sum(micro_ils),0) FROM reserved').fetchone()[0]
            if spent+cost>2_000_000:raise ValueError('EVALUATION_BUDGET_EXHAUSTED')
            self.conn.execute('INSERT INTO reserved VALUES(?,?)',(call_id,cost))
            self.conn.execute('COMMIT')
            return cost
        except BaseException:
            self.conn.execute('ROLLBACK');raise
    def close(self):self.conn.close()

    def reconcile_prior_spend(self,reviewed_total_micro_ils):
        """Monotonic top-up to an owner-reviewed cumulative spend/reservation floor.

        Never deletes or refunds existing reservations, including uncertain calls.
        The owner must reconcile invoices/previous physical tests before execution.
        """
        if type(reviewed_total_micro_ils)!=int or not 0<=reviewed_total_micro_ils<=2_000_000:
            raise ValueError('REVIEWED_PRIOR_SPEND_REQUIRED')
        self.conn.execute('BEGIN IMMEDIATE')
        try:
            spent=self.conn.execute('SELECT coalesce(sum(micro_ils),0) FROM reserved').fetchone()[0]
            if spent<reviewed_total_micro_ils:
                from uuid import uuid4
                self.conn.execute('INSERT INTO reserved VALUES(?,?)',('prior-'+str(uuid4()),reviewed_total_micro_ils-spent))
            self.conn.execute('COMMIT')
        except BaseException:
            self.conn.execute('ROLLBACK');raise
