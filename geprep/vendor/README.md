# Vendored third-party code

`humanize/` is a vendored snapshot of `humanize` 4.16.0, used only for English
`naturaldelta` formatting in the updater preferences UI.

- Locale activation is **unsupported by default**: the `locale/` translation data
  directory is not vendored, so `humanize.activate("de_DE")` (and other non-English
  locales without an explicit `path=`) raises `FileNotFoundError`. Call
  `deactivate()` or leave the default locale (`None`) for English text.
- `__lazy_modules__` hints referencing the un-vendored top-level `humanize.*`
  package name are omitted (they are inert on Python 3.12–3.14).
