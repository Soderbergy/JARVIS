"""Claude-callable Destiny 2 tools.

Core gear management (list/transfer/equip) plus: whole-account search, vault
space, currencies, postmaster (list/pull), in-game loadouts (list/equip),
max-power auto-equip, a weapons+subclass randomizer, and a Xûr check.

The Bungie client is created lazily and reused, so the first Destiny command
triggers the one-time OAuth login and manifest download; later commands are fast.
"""

from __future__ import annotations

import logging
import random

from jarvis.tools.base import NO_ARGS, tool
from jarvis.tools.destiny.client import (
    ARMOR_BUCKETS,
    GEAR_BUCKETS,
    SUBCLASS_BUCKET,
    TIER_EXOTIC,
    VAULT_CAPACITY,
    WEAPON_BUCKETS,
    XUR_VENDOR_HASH,
    BungieClient,
    BungieError,
)

log = logging.getLogger(__name__)

_client: BungieClient | None = None


def _get_client(context):
    global _client
    if _client is None:
        if context is None or context.cfg is None:
            raise RuntimeError("Destiny tools need the runtime context.")
        _client = BungieClient(context.cfg)
    return _client


def _find_one(client, item_name: str):
    matches = client.find_items(item_name)
    if not matches:
        return None, f"I couldn't find '{item_name}' in your inventory or vault."
    exact = [m for m in matches if m["name"].lower() == item_name.strip().lower()]
    pool = exact or matches
    # When there are duplicates, prefer the highest-power copy.
    return max(pool, key=lambda m: m.get("power") or 0), None


def _tolerant_transfer_to_vault(client, item) -> None:
    """Transfer to vault, tolerating 'not found' (Bungie profile lag => already moved)."""
    try:
        client.transfer_to_vault(item)
    except BungieError as exc:
        log.info("Vault transfer no-op/failed (%s) — likely already moved.", exc)


def _tolerant_transfer_to_character(client, item, character_id) -> None:
    try:
        client.transfer_to_character(item, character_id)
    except BungieError as exc:
        log.info("Character transfer no-op/failed (%s) — likely already there.", exc)


def _ensure_on_character(client, item, character_id) -> None:
    if item["characterId"] != character_id or item["location"] == "vault":
        if item["location"] != "vault":
            _tolerant_transfer_to_vault(client, item)
        _tolerant_transfer_to_character(client, item, character_id)


def _dedupe(names) -> list[str]:
    return list(dict.fromkeys(names))


# =========================================================================
#  Characters / gear basics
# =========================================================================
@tool(
    "destiny_current_loadout",
    "Describe the user's Destiny 2 characters: class and power (light) level. "
    "Use for 'what's my light level' or 'list my characters'.",
    NO_ARGS,
)
def destiny_current_loadout(context=None) -> str:
    client = _get_client(context)
    chars = client.characters()
    if not chars:
        return "You don't seem to have any Destiny characters."
    parts = [f"{info['class']} at {info['light']} power" for info in chars.values()]
    return "Your guardians: " + "; ".join(parts) + "."


@tool(
    "destiny_list_items",
    "Search the user's Destiny 2 gear for items matching a name and say where "
    "each one is (equipped, in a character's inventory, or the vault).",
    {
        "type": "object",
        "properties": {
            "item": {"type": "string", "description": "Item name or part of it, e.g. 'Gjallarhorn'."}
        },
        "required": ["item"],
    },
)
def destiny_list_items(item: str, context=None) -> str:
    client = _get_client(context)
    matches = client.find_items(item)
    if not matches:
        return f"No items matching '{item}' were found."
    lines = []
    for m in matches[:6]:
        where = m["location"]
        if m["characterId"] and where != "vault":
            cls = client.characters().get(m["characterId"], {}).get("class", "a character")
            where = f"{where} on your {cls}"
        lines.append(f"{m['name']} ({where})")
    return "Found: " + "; ".join(lines) + "."


@tool(
    "destiny_transfer_item",
    "Move a Destiny 2 item to the vault or to one of the user's characters. "
    "Destination is 'vault' or a class name (Titan, Hunter, Warlock).",
    {
        "type": "object",
        "properties": {
            "item": {"type": "string", "description": "The item to move, by name."},
            "destination": {
                "type": "string",
                "description": "'vault', or a class: Titan, Hunter, or Warlock.",
            },
        },
        "required": ["item", "destination"],
    },
)
def destiny_transfer_item(item: str, destination: str, context=None) -> str:
    client = _get_client(context)
    found, err = _find_one(client, item)
    if err:
        return err

    dest = (destination or "").strip().lower()
    if dest == "vault":
        if found["location"] == "vault":
            return f"{found['name']} is already in the vault."
        _tolerant_transfer_to_vault(client, found)
        return f"Moved {found['name']} to the vault."

    character_id = client.character_id_for_class(dest)
    if character_id is None:
        return f"'{destination}' isn't one of your classes (Titan, Hunter, Warlock)."
    if found["characterId"] == character_id and found["location"] != "vault":
        return f"{found['name']} is already on your {dest.title()}."

    if found["location"] != "vault":
        _tolerant_transfer_to_vault(client, found)
    _tolerant_transfer_to_character(client, found, character_id)
    return f"Moved {found['name']} to your {dest.title()}."


@tool(
    "destiny_equip_item",
    "Equip a Destiny 2 item on a character (moving it there first if needed). "
    "Class is optional; defaults to wherever the item currently is.",
    {
        "type": "object",
        "properties": {
            "item": {"type": "string", "description": "The item to equip, by name."},
            "character": {
                "type": "string",
                "description": "Optional class: Titan, Hunter, or Warlock.",
            },
        },
        "required": ["item"],
    },
)
def destiny_equip_item(item: str, character: str = "", context=None) -> str:
    client = _get_client(context)
    found, err = _find_one(client, item)
    if err:
        return err

    if character:
        character_id = client.character_id_for_class(character)
        if character_id is None:
            return f"'{character}' isn't one of your classes."
        _ensure_on_character(client, found, character_id)
    else:
        character_id = found["characterId"]
        if character_id is None:
            return f"{found['name']} is in the vault — tell me which character to equip it on."

    try:
        client.equip(found, character_id)
    except BungieError as exc:
        return f"I moved {found['name']} but couldn't equip it: {exc}"
    cls = client.characters().get(character_id, {}).get("class", "your guardian")
    return f"Equipped {found['name']} on your {cls}."


# =========================================================================
#  Search / vault / currencies
# =========================================================================
@tool(
    "destiny_search_items",
    "Search the user's entire account for gear by name, type/slot, and/or rarity. "
    "Examples: all exotics ('exotic_only'), 'hand cannon' (item_type), 'sparrow'.",
    {
        "type": "object",
        "properties": {
            "item": {"type": "string", "description": "Optional name substring."},
            "item_type": {
                "type": "string",
                "description": "Optional type/slot, e.g. 'Hand Cannon', 'Sniper Rifle', 'Sparrow', 'Helmet'.",
            },
            "exotic_only": {"type": "boolean", "description": "If true, only Exotic-tier items."},
        },
        "required": [],
    },
)
def destiny_search_items(item: str = "", item_type: str = "", exotic_only: bool = False, context=None) -> str:
    client = _get_client(context)
    q, t = item.strip().lower(), item_type.strip().lower()

    def match(it):
        if exotic_only and it["tier"] != TIER_EXOTIC:
            return False
        if q and q not in it["name"].lower():
            return False
        if t and t not in it["type"].lower():
            return False
        return True

    names = _dedupe(sorted(it["name"] for it in client.all_items() if match(it)))
    if not names:
        return "Nothing in your account matched that search."
    if len(names) > 15:
        return f"Found {len(names)} items, including: " + ", ".join(names[:15]) + "…"
    return "Found: " + ", ".join(names) + "."


@tool(
    "destiny_vault_space",
    "Report how full the user's Destiny 2 vault is (used and free slots).",
    NO_ARGS,
)
def destiny_vault_space(context=None) -> str:
    client = _get_client(context)
    used = client.vault_count()
    return f"Your vault holds {used} of {VAULT_CAPACITY} items — {VAULT_CAPACITY - used} slots free."


@tool(
    "destiny_currency",
    "Report the user's Destiny 2 currencies (Glimmer, Legendary Shards, Bright "
    "Dust, Enhancement Cores, etc.). Optionally filter by name.",
    {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Optional currency name to filter by, e.g. 'glimmer'."}
        },
        "required": [],
    },
)
def destiny_currency(name: str = "", context=None) -> str:
    client = _get_client(context)
    currencies = client.currencies()
    if name:
        n = name.strip().lower()
        hits = [c for c in currencies if n in c["name"].lower()]
        if hits:
            return "; ".join(f"{c['quantity']:,} {c['name']}" for c in hits) + "."
        return f"I couldn't find a currency called {name}."
    top = currencies[:8]
    return "You have: " + "; ".join(f"{c['quantity']:,} {c['name']}" for c in top) + "."


# =========================================================================
#  Postmaster
# =========================================================================
@tool(
    "destiny_postmaster_list",
    "List what's in the user's postmaster. Optionally for one class's character.",
    {
        "type": "object",
        "properties": {
            "character": {"type": "string", "description": "Optional class: Titan, Hunter, or Warlock."}
        },
        "required": [],
    },
)
def destiny_postmaster_list(character: str = "", context=None) -> str:
    client = _get_client(context)
    items = [it for it in client.all_items() if it["location"] == "postmaster"]
    if character:
        cid = client.character_id_for_class(character)
        items = [it for it in items if it["characterId"] == cid]
    if not items:
        return "Your postmaster is empty."
    names = _dedupe(it["name"] for it in items)
    tail = "…" if len(names) > 15 else ""
    return "In your postmaster: " + ", ".join(names[:15]) + tail + "."


@tool(
    "destiny_pull_from_postmaster",
    "Pull an item out of the user's postmaster into their inventory, by name.",
    {
        "type": "object",
        "properties": {
            "item": {"type": "string", "description": "Item name (or part) to pull, e.g. 'Enhancement Cores'."}
        },
        "required": ["item"],
    },
)
def destiny_pull_from_postmaster(item: str, context=None) -> str:
    client = _get_client(context)
    q = item.strip().lower()
    matches = [it for it in client.all_items() if it["location"] == "postmaster" and q in it["name"].lower()]
    if not matches:
        return f"I don't see '{item}' in your postmaster."
    pulled = []
    for it in matches[:5]:
        try:
            client.pull_from_postmaster(it)
            pulled.append(it["name"])
        except BungieError as exc:
            log.info("Pull failed for %s: %s", it["name"], exc)
    if not pulled:
        return f"I couldn't pull {item} — your inventory may be full."
    return "Pulled from the postmaster: " + ", ".join(_dedupe(pulled)) + "."


# =========================================================================
#  In-game loadouts
# =========================================================================
def _loadout_is_filled(loadout: dict) -> bool:
    if loadout.get("nameHash"):
        return True
    return any(x.get("itemInstanceId", "0") != "0" for x in loadout.get("items", []))


@tool(
    "destiny_list_loadouts",
    "List which in-game Loadout slots (1-10) are set up on a character.",
    {
        "type": "object",
        "properties": {
            "character": {"type": "string", "description": "Class: Titan, Hunter, or Warlock."}
        },
        "required": ["character"],
    },
)
def destiny_list_loadouts(character: str, context=None) -> str:
    client = _get_client(context)
    cid = client.character_id_for_class(character)
    if cid is None:
        return f"'{character}' isn't one of your classes."
    loadouts = client.loadouts(cid)
    filled = [i + 1 for i, lo in enumerate(loadouts) if _loadout_is_filled(lo)]
    if not filled:
        return f"Your {character.title()} has no saved loadouts."
    return f"Your {character.title()} has loadouts in slots: " + ", ".join(map(str, filled)) + "."


@tool(
    "destiny_equip_loadout",
    "Equip one of a character's saved in-game Loadouts by slot number (1-10).",
    {
        "type": "object",
        "properties": {
            "slot": {"type": "integer", "description": "Loadout slot number, 1 to 10."},
            "character": {"type": "string", "description": "Class: Titan, Hunter, or Warlock."},
        },
        "required": ["slot", "character"],
    },
)
def destiny_equip_loadout(slot: int, character: str, context=None) -> str:
    client = _get_client(context)
    cid = client.character_id_for_class(character)
    if cid is None:
        return f"'{character}' isn't one of your classes."
    index = int(slot) - 1
    if index < 0 or index > 9:
        return "Loadout slot must be between 1 and 10."
    try:
        client.equip_loadout(cid, index)
    except BungieError as exc:
        return f"I couldn't equip loadout {slot}: {exc}"
    return f"Equipped loadout {slot} on your {character.title()}."


# =========================================================================
#  Max power, randomizer, Xûr
# =========================================================================
@tool(
    "destiny_max_power",
    "Auto-equip the highest-power gear the user owns on a character to maximize "
    "their light/power level (like a quick max-power loadout).",
    {
        "type": "object",
        "properties": {
            "character": {"type": "string", "description": "Class: Titan, Hunter, or Warlock."}
        },
        "required": ["character"],
    },
)
def destiny_max_power(character: str, context=None) -> str:
    client = _get_client(context)
    cid = client.character_id_for_class(character)
    if cid is None:
        return f"'{character}' isn't one of your classes."
    ctype = client.characters()[cid]["classType"]

    best: dict[int, dict] = {}
    for it in client.all_items():
        b = it["def_bucket"]
        if b not in GEAR_BUCKETS or it["location"] == "postmaster" or it["power"] is None:
            continue
        if b in ARMOR_BUCKETS and it["classType"] not in (ctype, 3):
            continue
        if b not in best or it["power"] > best[b]["power"]:
            best[b] = it
    if not best:
        return "I couldn't find enough gear with power values to optimize."

    for it in best.values():
        _ensure_on_character(client, it, cid)
    for it in best.values():
        try:
            client.equip(it, cid)
        except BungieError as exc:
            log.info("Max-power skipped %s (%s).", it["name"], exc)  # exotic conflict, etc.

    powers = [it["power"] for it in best.values() if it["power"]]
    base = int(sum(powers) / len(powers)) if powers else 0
    return f"Equipped your highest-power gear on your {character.title()} — about {base} base power."


@tool(
    "destiny_randomize_loadout",
    "For fun: randomly equip a weapon in each slot (and a random subclass) on a "
    "character. Rock-and-roll roulette.",
    {
        "type": "object",
        "properties": {
            "character": {"type": "string", "description": "Class: Titan, Hunter, or Warlock."}
        },
        "required": ["character"],
    },
)
def destiny_randomize_loadout(character: str, context=None) -> str:
    client = _get_client(context)
    cid = client.character_id_for_class(character)
    if cid is None:
        return f"'{character}' isn't one of your classes."
    items = client.all_items()
    changes: list[str] = []

    for bucket in WEAPON_BUCKETS:
        cands = [it for it in items if it["def_bucket"] == bucket and it["location"] != "postmaster"]
        if not cands:
            continue
        pick = random.choice(cands)
        _ensure_on_character(client, pick, cid)
        try:
            client.equip(pick, cid)
            changes.append(pick["name"])
        except BungieError as exc:
            log.info("Randomize skipped %s (%s).", pick["name"], exc)

    subs = [it for it in items if it["def_bucket"] == SUBCLASS_BUCKET and it["characterId"] == cid]
    if subs:
        pick = random.choice(subs)
        try:
            client.equip(pick, cid)
            changes.append(pick["name"])
        except BungieError as exc:
            log.info("Randomize subclass skipped (%s).", exc)

    if not changes:
        return "I couldn't randomize anything — no eligible gear found."
    return (
        f"Randomized your {character.title()}: "
        + ", ".join(_dedupe(changes))
        + ". (Weapons and subclass; supers and aspects unchanged.)"
    )


@tool(
    "destiny_xur",
    "Check what Xûr, the weekend Exotic vendor, is currently selling. He visits "
    "Friday through Tuesday.",
    NO_ARGS,
)
def destiny_xur(context=None) -> str:
    client = _get_client(context)
    cid = client.any_character_id()
    try:
        hashes = client.vendor_sale_item_hashes(cid, XUR_VENDOR_HASH)
    except BungieError as exc:
        return (
            "Xûr isn't available right now — he visits from Friday to Tuesday. "
            f"(If it's the weekend, your Bungie app may need the 'Read Destiny "
            f"Vendors and Advisors' OAuth scope enabled. Details: {exc})"
        )
    if not hashes:
        return "Xûr doesn't appear to be selling anything at the moment."
    names = _dedupe(client.name_for(h) for h in hashes)
    return "Xûr is selling: " + ", ".join(names[:12]) + "."


# =========================================================================
#  Reliability: "best / highest-light" selection
# =========================================================================
@tool(
    "destiny_equip_best",
    "Equip the user's highest-power item matching a name or weapon/armor type on "
    "a character. e.g. 'equip my best hand cannon', 'give my Hunter its highest-light sniper'.",
    {
        "type": "object",
        "properties": {
            "item": {
                "type": "string",
                "description": "Item name or type/slot, e.g. 'Hand Cannon', 'Sniper Rifle', 'helmet'.",
            },
            "character": {"type": "string", "description": "Class: Titan, Hunter, or Warlock."},
        },
        "required": ["item", "character"],
    },
)
def destiny_equip_best(item: str, character: str, context=None) -> str:
    client = _get_client(context)
    cid = client.character_id_for_class(character)
    if cid is None:
        return f"'{character}' isn't one of your classes."
    ctype = client.characters()[cid]["classType"]
    q = item.strip().lower()

    cands = []
    for it in client.all_items():
        if it["location"] == "postmaster" or it["power"] is None:
            continue
        if q not in it["name"].lower() and q not in it["type"].lower():
            continue
        if it["def_bucket"] in ARMOR_BUCKETS and it["classType"] not in (ctype, 3):
            continue
        cands.append(it)
    if not cands:
        return f"I couldn't find a '{item}' with a power value."

    best = max(cands, key=lambda x: x["power"])
    _ensure_on_character(client, best, cid)
    try:
        client.equip(best, cid)
    except BungieError as exc:
        return f"I found {best['name']} but couldn't equip it: {exc}"
    return f"Equipped {best['name']} at {best['power']} power on your {character.title()}."


# =========================================================================
#  Briefing: character stats + this week
# =========================================================================
@tool(
    "destiny_character_stats",
    "Report a character's stats: Mobility, Resilience, Recovery, Discipline, "
    "Intellect, Strength. e.g. 'what's my Titan's resilience'.",
    {
        "type": "object",
        "properties": {
            "character": {"type": "string", "description": "Class: Titan, Hunter, or Warlock."}
        },
        "required": ["character"],
    },
)
def destiny_character_stats(character: str, context=None) -> str:
    client = _get_client(context)
    cid = client.character_id_for_class(character)
    if cid is None:
        return f"'{character}' isn't one of your classes."
    info = client.characters()[cid]
    stats = info.get("stats", {})
    if not stats:
        return f"I couldn't read your {character.title()}'s stats."
    order = ["Mobility", "Resilience", "Recovery", "Discipline", "Intellect", "Strength"]
    parts = [f"{s} {stats[s]}" for s in order if s in stats]
    return f"Your {info['class']} at {info['light']} power — " + ", ".join(parts) + "."


@tool(
    "destiny_this_week",
    "Summarize this week's rotating Destiny 2 activities (Nightfall, raid/dungeon "
    "rotators, Trials, weekly milestones).",
    NO_ARGS,
)
def destiny_this_week(context=None) -> str:
    client = _get_client(context)
    try:
        milestones = client.public_milestones()
    except BungieError as exc:
        return f"I couldn't fetch this week's activities: {exc}"

    lines = []
    for mhash, m in milestones.items():
        name = client.milestone_name(mhash)
        activities = _dedupe(
            client.activity_name(a.get("activityHash")) for a in m.get("activities", [])
        )
        activities = [a for a in activities if a]
        if name and activities:
            lines.append(f"{name}: {activities[0]}")
        elif name:
            lines.append(name)
        elif activities:
            lines.append(activities[0])
    lines = _dedupe(x for x in lines if x)
    if not lines:
        return "I couldn't find this week's rotating activities."
    return "This week in Destiny — " + "; ".join(lines[:12]) + "."


# =========================================================================
#  Bulk operations + snapshot
# =========================================================================
@tool(
    "destiny_bulk_transfer",
    "Move ALL items matching a filter to the vault or a character. e.g. 'vault all "
    "my exotics', 'move all my hand cannons to my Hunter'. Give at least one filter.",
    {
        "type": "object",
        "properties": {
            "destination": {"type": "string", "description": "'vault' or a class: Titan, Hunter, Warlock."},
            "item_type": {"type": "string", "description": "Optional type/slot, e.g. 'Hand Cannon'."},
            "name": {"type": "string", "description": "Optional name substring."},
            "exotic_only": {"type": "boolean", "description": "If true, only Exotic-tier items."},
        },
        "required": ["destination"],
    },
)
def destiny_bulk_transfer(
    destination: str, item_type: str = "", name: str = "", exotic_only: bool = False, context=None
) -> str:
    client = _get_client(context)
    dest = (destination or "").strip().lower()
    target_cid = None
    if dest != "vault":
        target_cid = client.character_id_for_class(dest)
        if target_cid is None:
            return f"'{destination}' isn't 'vault' or one of your classes."

    q, t = name.strip().lower(), item_type.strip().lower()
    if not (q or t or exotic_only):
        return "Tell me what to move — a type, a name, or 'exotics'."

    def match(it):
        if it["location"] in ("postmaster", "equipped"):
            return False  # can't move equipped or postmaster items directly
        if exotic_only and it["tier"] != TIER_EXOTIC:
            return False
        if q and q not in it["name"].lower():
            return False
        if t and t not in it["type"].lower():
            return False
        return True

    items = [it for it in client.all_items() if match(it)]
    if not items:
        return "Nothing matched that filter to move."

    moved = 0
    for it in items[:50]:  # cap to stay within Bungie rate limits
        if dest == "vault":
            if it["location"] != "vault":
                _tolerant_transfer_to_vault(client, it)
                moved += 1
        else:
            if it["characterId"] != target_cid or it["location"] == "vault":
                if it["location"] != "vault":
                    _tolerant_transfer_to_vault(client, it)
                _tolerant_transfer_to_character(client, it, target_cid)
                moved += 1
    where = "the vault" if dest == "vault" else f"your {dest.title()}"
    return f"Moved {moved} item(s) to {where}."


@tool(
    "destiny_pull_all_postmaster",
    "Pull everything out of the user's postmaster into their inventory. Optionally "
    "for one class's character.",
    {
        "type": "object",
        "properties": {
            "character": {"type": "string", "description": "Optional class: Titan, Hunter, or Warlock."}
        },
        "required": [],
    },
)
def destiny_pull_all_postmaster(character: str = "", context=None) -> str:
    client = _get_client(context)
    items = [it for it in client.all_items() if it["location"] == "postmaster"]
    if character:
        cid = client.character_id_for_class(character)
        items = [it for it in items if it["characterId"] == cid]
    if not items:
        return "Your postmaster is empty."
    pulled = 0
    for it in items[:30]:
        try:
            client.pull_from_postmaster(it)
            pulled += 1
        except BungieError as exc:
            log.info("Pull failed for %s: %s", it["name"], exc)
    return f"Pulled {pulled} item(s) from the postmaster."


@tool(
    "destiny_snapshot_loadout",
    "Save the character's currently-equipped setup into an in-game Loadout slot "
    "(1-10). e.g. 'save my current setup as loadout 4'.",
    {
        "type": "object",
        "properties": {
            "slot": {"type": "integer", "description": "Loadout slot number, 1 to 10."},
            "character": {"type": "string", "description": "Class: Titan, Hunter, or Warlock."},
        },
        "required": ["slot", "character"],
    },
)
def destiny_snapshot_loadout(slot: int, character: str, context=None) -> str:
    client = _get_client(context)
    cid = client.character_id_for_class(character)
    if cid is None:
        return f"'{character}' isn't one of your classes."
    index = int(slot) - 1
    if index < 0 or index > 9:
        return "Loadout slot must be between 1 and 10."
    try:
        client.snapshot_loadout(cid, index)
    except BungieError as exc:
        return f"I couldn't save loadout {slot}: {exc}"
    return f"Saved your current setup to loadout {slot} on your {character.title()}."


# =========================================================================
#  Full subclass randomizer + weapon inspection
# =========================================================================
@tool(
    "destiny_randomize_subclass",
    "For fun: randomize the equipped subclass's super, abilities, aspects and "
    "fragments on a character. Experimental — some random combos may be skipped.",
    {
        "type": "object",
        "properties": {
            "character": {"type": "string", "description": "Class: Titan, Hunter, or Warlock."}
        },
        "required": ["character"],
    },
)
def destiny_randomize_subclass(character: str, context=None) -> str:
    client = _get_client(context)
    cid = client.character_id_for_class(character)
    if cid is None:
        return f"'{character}' isn't one of your classes."

    subclass = next(
        (
            it
            for it in client.all_items()
            if it["def_bucket"] == SUBCLASS_BUCKET
            and it["characterId"] == cid
            and it["location"] == "equipped"
        ),
        None,
    )
    if subclass is None:
        return "I couldn't find your equipped subclass."

    sockets_map, reusable_map = client.instance_sockets()
    iid = subclass["instanceId"]
    sockets = sockets_map.get(iid, {}).get("sockets", [])
    reusable = reusable_map.get(iid, {}).get("plugs", {})

    changed = 0
    for i, sock in enumerate(sockets):
        options = [o["plugItemHash"] for o in reusable.get(str(i), []) if o.get("plugItemHash")]
        if len(options) < 2:
            continue
        current = sock.get("plugHash")
        choices = [p for p in options if p != current] or options
        try:
            client.insert_plug_free(iid, cid, i, random.choice(choices))
            changed += 1
        except BungieError as exc:
            log.info("Subclass slot %d skipped (%s).", i, exc)  # invalid combo, etc.

    if changed == 0:
        return "I couldn't randomize the subclass — no swappable options were available."
    return (
        f"Randomized your {character.title()}'s subclass — {changed} slot(s) rerolled. "
        "Super, abilities, aspects and fragments are a surprise now."
    )


@tool(
    "destiny_inspect_weapon",
    "Read the perks currently on one of the user's weapons or armor pieces, by "
    "name. e.g. 'what perks are on my Fatebringer'.",
    {
        "type": "object",
        "properties": {
            "item": {"type": "string", "description": "The item to inspect, by name."}
        },
        "required": ["item"],
    },
)
def destiny_inspect_weapon(item: str, context=None) -> str:
    client = _get_client(context)
    found, err = _find_one(client, item)
    if err:
        return err
    sockets_map, _ = client.instance_sockets()
    sockets = sockets_map.get(found["instanceId"], {}).get("sockets", [])
    if not sockets:
        return f"I couldn't read the perks on {found['name']}."
    perks = []
    for s in sockets:
        if not s.get("isVisible", True):
            continue
        plug = s.get("plugHash")
        if not plug:
            continue
        pname = client.name_for(plug)
        if pname and pname not in perks and not pname.lower().startswith("empty"):
            perks.append(pname)
    if not perks:
        return f"{found['name']} doesn't have any notable perks to read."
    return f"{found['name']} has: " + ", ".join(perks[:8]) + "."
