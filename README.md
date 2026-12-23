# zakup-kz

Skill and CLIs (`zakup-goszakup`, `zakup-samruk`, `zakup-eurasiantech`, `zakup`, `tenders`) for Kazakhstan procurement on `zakup.gov.kz`, `zakup.sk.kz`, and `eurasiantech-tender.kz`.

## CLI Entrypoints

- `scripts/zakup-goszakup` — standalone CLI for unified Goszakup (`zakup.gov.kz`)
- `scripts/zakup-samruk` — standalone CLI for Samruk-Kazyna (`zakup.sk.kz`)
- `scripts/zakup-eurasiantech` — standalone CLI for EurasianTech-Tender (`eurasiantech-tender.kz`)
- `scripts/zakup` — platform-first router (`zakup goszakup|samruk|eurasiantech ...`, `keywords`, `scan-docs`)
- `scripts/tenders` — compatibility workspace wrapper auto-detecting platform from `--workspace DIR` or `cwd`

## Structure

- `SKILL.md` — skill definition and core workflows
- `references/` — platform, auth, workspace, spec-scanning, and submission guides
- `scripts/platforms/` — `goszakup/`, `samruk/`, and `eurasiantech/` modules (`relogin.sh`, browser/API clients)
- `scripts/zakup_core/` — shared errors, keyword sets/OCR scanning, and workspace state helpers
- `tests/` — Python (`unittest`) and Node (`node --test`) unit test suites

## Install / Update

```bash
npx skills add arcbomi/zakup-kz
git clone https://github.com/arcbomi/zakup-kz.git
```
