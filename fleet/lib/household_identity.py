"""Compatibility shim: Discord user ID -> household account now lives in
lib/principals.py (ANDURIL consolidation, 2026-09-30).

This module IS lib/principals.py (same module object, via sys.modules), so
`household_identity.REGISTRY_PATH = ...` still redirects `account_for`,
`member_for`, `attribute` and `is_household` exactly as before, and
`household_identity.account_for is principals.account_for`.
Remove once no caller imports `household_identity`
(lib/herald/discord_adapter.py, bin/nostos-discord-inlet.py).
"""
import sys

try:  # package import (`import lib.household_identity`) or bare (lib/ on sys.path)
    from . import principals as _principals
except ImportError:
    import principals as _principals

sys.modules[__name__] = _principals
