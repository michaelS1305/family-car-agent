# iOS asset system

## Active resources

`assets/` contains retained source artwork. The canonical package copies `Sources/FamilyCarAgent/Resources/AppAssets/` and `Resources/EntryAssets/` as declared in `Package.swift`. `AppAsset.swift` loads AppAssets; entry resources remain separate. Preserve filenames, image ratios, transparency and light/dark handling used by the actual view.

## Updating artwork

1. Locate the source under `assets/` and the consuming view/loader before editing.
2. Prepare the reviewed derivative without overwriting unrelated sources; inspect dimensions, transparency and appearance.
3. Update only the intended packaged resource and any necessary loader mapping.
4. Run resource checks under `Checks/`, compile on Xcode and verify affected screens in light/dark and on a device when appropriate.

An old workstation-temporary export script is not a reproducible repository build step. No automatic asset regeneration is promised here. Do not introduce a dependency on temporary files or a second asset catalog.

## Retired pipeline

The duplicate AssetSources copies, LegacyAssets catalog, old manifest and generated CSV report were removed in the approved cleanup. Retained `assets/` sources and active package resources remain. This removes files from the working tree, not Git history. Do not restore the legacy catalog to the app build. Previous probe/export counts describe historical validation only, not present resource coverage.
