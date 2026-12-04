"""Create private Emergency verification input; run outside public packaging logs."""
from __future__ import annotations

import argparse
import getpass
import json
from pathlib import Path
import os
import sys

SOURCE_ROOT = Path(__file__).resolve().parents[1]
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))

from services.emergency_activation import create_policy


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(SOURCE_ROOT.parent):
        raise SystemExit('Private output must be outside the source checkout')
    code = getpass.getpass('Emergency code: ')
    confirmation = getpass.getpass('Confirm: ')
    if code != confirmation:
        raise SystemExit('Input does not match')
    policy = create_policy(code)
    code = confirmation = ''
    # Refuse overwrite. This file must remain private, outside the checkout.
    descriptor = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'w', encoding='utf-8') as output:
        json.dump(policy, output, separators=(',', ':'), sort_keys=True)
    print('Private verification input created')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
