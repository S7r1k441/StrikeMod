"""Generate offline StrikeMod license keys (development / testers / giveaways).

    py tools\\make_key.py pro                # never expires
    py tools\\make_key.py pro 2027-01-31     # subscription-style expiry

Set the STRIKEMOD_KEY_SECRET environment variable to the same value when building
the app and generating keys. Offline keys can be forged by anyone who digs the
secret out of the app, so use the RemoteProvider in licensing.py once you sell.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from strikemod.licensing import OfflineKeyProvider, PLANS  # noqa: E402

if len(sys.argv) < 2 or sys.argv[1] not in PLANS:
    sys.exit(f"usage: make_key.py <{'|'.join(PLANS)}> [YYYY-MM-DD]")
print(OfflineKeyProvider.make_key(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else ""))
