"""5.3 starts with collection closed, including clean installs and imported data.

No production cutover authority/broker exists yet. A DB flag, JSON receipt,
environment variable, registration success or synthetic rehearsal cannot open it.
Tests inject a fake at this ordinary in-process boundary; none is packaged.
"""


def collection_permitted():
    return False


HOLD_REASON = "collector_cutover_authority_unavailable"
