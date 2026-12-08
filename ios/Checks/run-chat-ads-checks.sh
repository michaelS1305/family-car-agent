#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
swift_bin="${SWIFT_BIN:-/home/micha/.local/share/swiftly/bin/swiftc}"
out=$(mktemp -d /tmp/fca-ios-ads.XXXXXX)
trap 'rm -rf "$out"' EXIT
for mode in development production debug; do
  flags=(-Onone)
  if [[ "$mode" == production ]]; then flags+=(-D FCA_PRODUCTION); fi
  if [[ "$mode" == debug ]]; then flags+=(-D DEBUG); fi
  "$swift_bin" "${flags[@]}" -swift-version 6 -warnings-as-errors \
    Sources/FamilyCarAgent/Auth/AuthCore.swift Sources/FamilyCarAgent/Chat/ChatCore.swift \
    Sources/FamilyCarAgent/Ads/ChatAdsCore.swift Checks/ChatAdsChecks.swift -o "$out/$mode"
  "$out/$mode" > "$out/$mode.log"
  tail -n 1 "$out/$mode.log"
  if [[ "$mode" != debug ]] && LC_ALL=C grep -aFq 'FCA_ADS_DIAG' "$out/$mode"; then
    echo 'FAIL: ad diagnostic marker in non-Development-Debug binary'; exit 1
  fi
done
