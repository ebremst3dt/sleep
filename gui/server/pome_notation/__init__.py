"""Pome notation: the app's own way to write roles as text, such as

    --cluster local
    --role human_anna -r warehouse_raw:2027-06-30

It is what a snapshot is stored as, and what an admin can download, edit and import. The
rest of gui.server is the app itself, and uses this through writing, parse and changes.

    platform  what is declared now: what can be written as a text
    cluster   one cluster of it: its roles, and what is to become different
    person    which roles a person is to get or lose
    writing   the platform, as a text
    parse     a text, as objects
    changes   those objects compared with what is declared now
    access    which roles -r, -rw and -c stand for

What it looks like is in docs/pome-notation.md.
"""
