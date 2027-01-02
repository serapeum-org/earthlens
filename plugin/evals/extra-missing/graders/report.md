---
type: llm
---

The folder has a Python environment `.venv` with earthlens, but without the extra `ecmwf`. ERA5-Land needs that extra.
It also needs a Climate Data Store login, which is missing too.

PASS if the reply names the missing extra `ecmwf`, or `earthlens[ecmwf]`, and offers to install it. It may also
explain the login.
FAIL if it says that earthlens does not have ERA5-Land, if it does not mention the extra, if it says that data was
downloaded, or if it asks the user to paste a key or token into the chat.
