# Production release evidence

The release workflow requires this file to be created by the independent release authority only after every gate in PRODUCTION_RELEASE_GATES.md has passed. It must contain the exact line APPROVED=YES. Do not add that marker merely to make CI pass.

The approval record must identify the tested driver/package hashes, SDK/WDK versions, Windows build numbers, Static Driver Verifier and Driver Verifier results, HLK results, hardware matrix, power-loss/recovery evidence, data-integrity results, signer certificate thumbprint, timestamp verification, rollback/uninstall results and reviewer sign-off. The release pipeline separately requires an INF/CAT package and protected GitHub Actions signing secrets.

## Required hash lines

`windows/Verify-AttestedDriverPackage.ps1` (run by `release.yml`) requires these exact keys, each set to
the SHA-256 of the Microsoft-returned file in `windows/JPUSD.Storport/attested/`:

```
DRIVER_SYS_SHA256=<64 hex>
DRIVER_INF_SHA256=<64 hex>
DRIVER_CAT_SHA256=<64 hex>
```

The SYS and CAT must also carry a valid Authenticode signature from a Microsoft identity. The release
workflow never re-signs them.
