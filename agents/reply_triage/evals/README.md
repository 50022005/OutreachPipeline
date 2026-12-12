# Evals

cases.json contains three normal and two adversarial classification cases. pipeline eval runs these without credentials or model calls. tests/test_inbox.py covers parsing, correlation, bounces, complaints, suppression, G3, edits, source changes, Maildir progress, and read-only IMAP checkpoint behavior. Live model/provider acceptance remains pending human activation and configuration; deterministic results are not LLM quality scores.
