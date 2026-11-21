"""Soulseek search + download support for libsync.

The layering is deliberate so the bulk of the logic is testable without a network
connection or the (beta) aioslsk dependency:

- ``models``, ``ranking``, ``cache`` are pure-Python and import no aioslsk.
- ``config`` and ``engine`` own all aioslsk interaction; aioslsk is imported
  lazily inside functions so importing these modules never hard-fails.
"""
