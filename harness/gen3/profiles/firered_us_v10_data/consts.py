# GENERATED FILE. Do not edit by hand: re-run tools/gen_tables.py.
#
# Status condition bits and party substructure orders.
#
# Source: the pret decompilation of Pokemon FireRed, parsed as text.
#   pret commit (source):  e93eb12a336fb97df420b0961753d8a3713c9fcc
#   Source files (SHA-1):
#     c141af539996  include/constants/battle.h
#     452983448a4c  src/pokemon.c
#
# STATUS1_* are the bits of a Pokemon's status field (battle.h). STATUS1_SLEEP and
# STATUS1_TOXIC_COUNTER are multi-bit masks, STATUS1_ANY and STATUS1_PSN_ANY unions.
#
# SUBSTRUCT_ORDERS[personality % 24] = (g, a, e, m): the position (0..3) within the
# 48-byte encrypted block at which the Growth, Attacks, EVs and Misc substructs sit.
# From the SUBSTRUCT_CASE table in src/pokemon.c, where case n lists, for substruct
# types 0, 1, 2, 3 in that order, the slot each is stored in.
#
# Regenerate: python3 tools/gen_tables.py --pret vendor/pret/pokefirered --out harness/gen3/profiles/firered_us_v10_data

STATUS1 = {
    "STATUS1_NONE":          0x0,
    "STATUS1_SLEEP":         0x7,
    "STATUS1_POISON":        0x8,
    "STATUS1_BURN":          0x10,
    "STATUS1_FREEZE":        0x20,
    "STATUS1_PARALYSIS":     0x40,
    "STATUS1_TOXIC_POISON":  0x80,
    "STATUS1_PSN_ANY":       0x88,
    "STATUS1_ANY":           0xFF,
    "STATUS1_TOXIC_COUNTER": 0xF00,
}

SUBSTRUCT_ORDERS = {
    0: (0, 1, 2, 3),
    1: (0, 1, 3, 2),
    2: (0, 2, 1, 3),
    3: (0, 3, 1, 2),
    4: (0, 2, 3, 1),
    5: (0, 3, 2, 1),
    6: (1, 0, 2, 3),
    7: (1, 0, 3, 2),
    8: (2, 0, 1, 3),
    9: (3, 0, 1, 2),
    10: (2, 0, 3, 1),
    11: (3, 0, 2, 1),
    12: (1, 2, 0, 3),
    13: (1, 3, 0, 2),
    14: (2, 1, 0, 3),
    15: (3, 1, 0, 2),
    16: (2, 3, 0, 1),
    17: (3, 2, 0, 1),
    18: (1, 2, 3, 0),
    19: (1, 3, 2, 0),
    20: (2, 1, 3, 0),
    21: (3, 1, 2, 0),
    22: (2, 3, 1, 0),
    23: (3, 2, 1, 0),
}
