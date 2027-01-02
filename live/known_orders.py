"""
Filled broker orders that have no trades row, and why. See docs/untracked-orders.md.

Anything filled, untracked and not listed here is new, and is reported as a problem.
"""

KNOWN_UNTRACKED = {
    "b5d84aaf-5433-4a0c-a2d4-3177652c7a2e":
        "Duplicate: the same buy was submitted twice on 2026-03-17",
    "7c1f580f-83a9-46aa-9571-7a49ac86f327":
        "Deleted trade row, restore held: part of the META decision",
    "dfa3382a-93c1-43df-848c-1207824537be":
        "Placed by the test suite, 2026-08",
    "df628cff-1e41-414e-bac6-5726f9bbd93a":
        "Placed by the test suite, 2026-08",
    "37cef138-b84e-4546-97cc-1a9ca22d7fad":
        "Placed by the test suite, 2026-08",
    "74c8a231-2b65-4090-912c-ad10020a60c8":
        "Placed by the test suite, 2026-08",
}
