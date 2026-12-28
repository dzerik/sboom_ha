# Security policy

[Report a vulnerability privately](https://github.com/dzerik/sboom_ha/security/advisories/new).
Include the integration and Home Assistant versions, impact, and steps to
reproduce with synthetic data. Remove tokens, cookies, QR codes, addresses
and signed URLs from logs. Revoke any exposed credentials.

## Automated checks

CodeQL scans source code and GitHub Actions. Dependabot checks for updates
weekly. Pull requests are checked for vulnerable dependencies.

CI audits the packages in `manifest.json` and their dependencies with the Home Assistant constraints pinned in the workflow. It also checks Pillow supplied by Home Assistant. The workflow records a warning for the unfixed ImageMath advisory on Pillow 13.0.0 and fails if a fix appears or the severity increases.

See the [security workflow](.github/workflows/security.yml) for details.
