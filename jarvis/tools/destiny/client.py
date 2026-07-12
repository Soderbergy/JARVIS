"""BungieClient — authenticated Destiny 2 API access + manifest name lookups."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

from jarvis.config import DATA_DIR
from jarvis.tools.destiny.auth import get_access_token

log = logging.getLogger(__name__)

BASE = "https://www.bungie.net/Platform"
# v2 index stores extra fields (tier/class/bucket) — new filename forces a refresh.
_MANIFEST_CACHE = DATA_DIR / "destiny_items_v2.json"
_MANIFEST_MAX_AGE = 7 * 24 * 3600  # refresh weekly

CLASS_NAMES = {0: "Titan", 1: "Hunter", 2: "Warlock", 3: "Guardian"}
CLASS_BY_NAME = {v.lower(): k for k, v in CLASS_NAMES.items()}

# Inventory bucket hashes (an item's "slot").
WEAPON_BUCKETS = {1498876634: "Kinetic", 2465295065: "Energy", 953998645: "Power"}
ARMOR_BUCKETS = {
    3448274439: "Helmet",
    3551918588: "Gauntlets",
    14239492: "Chest",
    20886954: "Legs",
    1585787867: "Class Item",
}
GEAR_BUCKETS = {**WEAPON_BUCKETS, **ARMOR_BUCKETS}  # the 8 power-relevant slots
SUBCLASS_BUCKET = 3284755031
POSTMASTER_BUCKET = 215593132
VAULT_BUCKET = 138197802
VAULT_CAPACITY = 700
XUR_VENDOR_HASH = 2190858386
TIER_EXOTIC = 6

# Character stat hashes (component 200 -> character.stats).
STAT_HASHES = {
    2996146975: "Mobility",
    392767087: "Resilience",
    1943323491: "Recovery",
    1735777505: "Discipline",
    144602215: "Intellect",
    4244567218: "Strength",
}

_PROFILE_TTL = 8  # seconds — coalesces repeated reads within one voice command


class BungieError(RuntimeError):
    pass


class BungieClient:
    def __init__(self, cfg):
        self._cfg = cfg
        self._membership: tuple[int, str] | None = None
        self._items: dict[str, dict] | None = None
        self._name_tables: dict[str, dict[str, str]] = {}
        self._profile_cache: dict[str, tuple[float, dict]] = {}

    # -- HTTP ----------------------------------------------------------------
    def _headers(self, auth: bool = True) -> dict:
        headers = {"X-API-Key": self._cfg.secrets.bungie_api_key}
        if auth:
            headers["Authorization"] = f"Bearer {get_access_token(self._cfg)}"
        return headers

    def _get(self, path: str, params: dict | None = None, auth: bool = True) -> dict:
        import requests

        r = requests.get(BASE + path, params=params, headers=self._headers(auth), timeout=20)
        return _unwrap(r)

    def _post(self, path: str, body: dict) -> dict:
        import requests

        headers = self._headers(auth=True)
        headers["Content-Type"] = "application/json"
        r = requests.post(BASE + path, data=json.dumps(body), headers=headers, timeout=20)
        return _unwrap(r)

    # -- membership ----------------------------------------------------------
    def membership(self) -> tuple[int, str]:
        if self._membership is not None:
            return self._membership
        data = self._get("/User/GetMembershipsForCurrentUser/")
        memberships = data.get("destinyMemberships", [])
        if not memberships:
            raise BungieError("No Destiny accounts found on this Bungie profile.")
        primary_id = data.get("primaryMembershipId")
        chosen = next(
            (m for m in memberships if m.get("membershipId") == primary_id), memberships[0]
        )
        self._membership = (int(chosen["membershipType"]), str(chosen["membershipId"]))
        return self._membership

    # -- profile / characters ------------------------------------------------
    def profile(self, components: list[int]) -> dict:
        comps = ",".join(str(c) for c in sorted(components))
        cached = self._profile_cache.get(comps)
        if cached is not None and (time.time() - cached[0]) < _PROFILE_TTL:
            return cached[1]
        mtype, mid = self.membership()
        data = self._get(f"/Destiny2/{mtype}/Profile/{mid}/", params={"components": comps})
        self._profile_cache[comps] = (time.time(), data)
        return data

    def _bust_cache(self) -> None:
        """Drop cached profile reads after a mutation so the next read is fresh."""
        self._profile_cache.clear()

    def characters(self) -> dict[str, dict]:
        data = self.profile([200])
        chars = data.get("characters", {}).get("data", {})
        out = {}
        for cid, c in chars.items():
            stats = {
                STAT_HASHES[int(h)]: v
                for h, v in c.get("stats", {}).items()
                if int(h) in STAT_HASHES
            }
            out[cid] = {
                "class": CLASS_NAMES.get(c.get("classType", 3), "Guardian"),
                "light": c.get("light", 0),
                "classType": c.get("classType", 3),
                "stats": stats,
            }
        return out

    def character_id_for_class(self, class_name: str) -> str | None:
        want = CLASS_BY_NAME.get((class_name or "").strip().lower())
        if want is None:
            return None
        for cid, info in self.characters().items():
            if info["classType"] == want:
                return cid
        return None

    def any_character_id(self) -> str:
        return next(iter(self.characters()))

    # -- manifest (hash -> details) -----------------------------------------
    def items(self) -> dict[str, dict]:
        if self._items is not None:
            return self._items
        fresh = _MANIFEST_CACHE.exists() and (
            time.time() - _MANIFEST_CACHE.stat().st_mtime
        ) < _MANIFEST_MAX_AGE
        if fresh:
            self._items = json.loads(_MANIFEST_CACHE.read_text("utf-8"))
            return self._items
        self._items = self._download_item_manifest()
        _MANIFEST_CACHE.write_text(json.dumps(self._items), "utf-8")
        return self._items

    def _download_item_manifest(self) -> dict[str, dict]:
        import requests

        log.info("Downloading Destiny item manifest (one-time, ~large)...")
        manifest = self._get("/Destiny2/Manifest/", auth=False)
        path = manifest["jsonWorldComponentContentPaths"]["en"]["DestinyInventoryItemDefinition"]
        full = requests.get("https://www.bungie.net" + path, timeout=120).json()
        index: dict[str, dict] = {}
        for h, d in full.items():
            name = d.get("displayProperties", {}).get("name", "")
            if not name:
                continue
            inv = d.get("inventory", {})
            index[h] = {
                "name": name,
                "type": d.get("itemTypeDisplayName", ""),
                "tier": inv.get("tierType", 0),
                "class": d.get("classType", 3),
                "bucket": inv.get("bucketTypeHash", 0),
            }
        log.info("Manifest cached: %d named items.", len(index))
        return index

    def name_for(self, item_hash) -> str:
        return self.items().get(str(item_hash), {}).get("name", f"item {item_hash}")

    # -- unified item view ---------------------------------------------------
    def all_items(self) -> list[dict]:
        """Every instanced item across vault + characters, enriched with power/slot.

        Each entry: hash, instanceId, name, type, tier, classType, def_bucket,
        live_bucket, power, quantity, location, characterId.
        location is one of: vault, inventory, equipped, postmaster.
        """
        data = self.profile([102, 201, 205, 300])
        index = self.items()
        instances = data.get("itemComponents", {}).get("instances", {}).get("data", {})

        def power(iid):
            return instances.get(iid, {}).get("primaryStat", {}).get("value")

        results: list[dict] = []

        def add(entry, location, character_id):
            iid = entry.get("itemInstanceId")
            if not iid:
                return
            d = index.get(str(entry["itemHash"]), {})
            live_bucket = entry.get("bucketHash", 0)
            loc = "postmaster" if live_bucket == POSTMASTER_BUCKET else location
            results.append(
                {
                    "hash": entry["itemHash"],
                    "instanceId": iid,
                    "name": d.get("name", str(entry["itemHash"])),
                    "type": d.get("type", ""),
                    "tier": d.get("tier", 0),
                    "classType": d.get("class", 3),
                    "def_bucket": d.get("bucket", 0),
                    "live_bucket": live_bucket,
                    "power": power(iid),
                    "quantity": entry.get("quantity", 1),
                    "location": loc,
                    "characterId": character_id,
                }
            )

        for it in data.get("profileInventory", {}).get("data", {}).get("items", []):
            add(it, "vault", None)
        for cid, inv in data.get("characterInventories", {}).get("data", {}).items():
            for it in inv.get("items", []):
                add(it, "inventory", cid)
        for cid, eq in data.get("characterEquipment", {}).get("data", {}).items():
            for it in eq.get("items", []):
                add(it, "equipped", cid)
        return results

    def find_items(self, query: str) -> list[dict]:
        """Instanced items matching ``query`` (excludes postmaster).

        Tries a substring match first, then falls back to fuzzy matching so
        speech-to-text mis-hears ('gyro horn' -> 'Gjallarhorn') still resolve.
        """
        q = (query or "").strip().lower()
        items = [it for it in self.all_items() if it["location"] != "postmaster"]
        exact = [it for it in items if q in it["name"].lower()]
        if exact:
            return exact

        import difflib

        names = list({it["name"] for it in items})
        close = set(difflib.get_close_matches(query, names, n=3, cutoff=0.6))
        # Also match if most words of a name are close to the query.
        return [it for it in items if it["name"] in close]

    # -- currencies / vault --------------------------------------------------
    def currencies(self) -> list[dict]:
        data = self.profile([103])
        items = data.get("profileCurrencies", {}).get("data", {}).get("items", [])
        return [{"name": self.name_for(i["itemHash"]), "quantity": i.get("quantity", 0)} for i in items]

    def vault_count(self) -> int:
        data = self.profile([102])
        items = data.get("profileInventory", {}).get("data", {}).get("items", [])
        return sum(1 for i in items if i.get("bucketHash") == VAULT_BUCKET)

    # -- loadouts ------------------------------------------------------------
    def loadouts(self, character_id: str) -> list[dict]:
        """The character's in-game loadout slots. Empty slots have nameHash 0."""
        data = self.profile([1100])
        per_char = data.get("characterLoadouts", {}).get("data", {})
        return per_char.get(character_id, {}).get("loadouts", [])

    def equip_loadout(self, character_id: str, index: int) -> None:
        mtype, _ = self.membership()
        self._post(
            "/Destiny2/Actions/Loadouts/EquipLoadout/",
            {"loadoutIndex": index, "characterId": character_id, "membershipType": mtype},
        )
        self._bust_cache()

    def snapshot_loadout(self, character_id: str, index: int) -> None:
        mtype, _ = self.membership()
        self._post(
            "/Destiny2/Actions/Loadouts/SnapshotLoadout/",
            {"loadoutIndex": index, "characterId": character_id, "membershipType": mtype},
        )

    # -- postmaster ----------------------------------------------------------
    def pull_from_postmaster(self, item: dict) -> None:
        mtype, _ = self.membership()
        self._post(
            "/Destiny2/Actions/Items/PullFromPostmaster/",
            {
                "itemReferenceHash": item["hash"],
                "itemId": item["instanceId"],
                "stackSize": item.get("quantity", 1),
                "characterId": item["characterId"],
                "membershipType": mtype,
            },
        )
        self._bust_cache()

    # -- vendors (Xur) -------------------------------------------------------
    def vendor_sale_item_hashes(self, character_id: str, vendor_hash: int) -> list[int]:
        mtype, mid = self.membership()
        data = self._get(
            f"/Destiny2/{mtype}/Profile/{mid}/Character/{character_id}/Vendors/{vendor_hash}/",
            params={"components": "402"},
        )
        sales = data.get("sales", {}).get("data", {})
        return [s["itemHash"] for s in sales.values() if s.get("itemHash")]

    # -- actions -------------------------------------------------------------
    def transfer_to_vault(self, item: dict) -> None:
        mtype, _ = self.membership()
        self._post(
            "/Destiny2/Actions/Items/TransferItem/",
            {
                "itemReferenceHash": item["hash"],
                "stackSize": 1,
                "transferToVault": True,
                "itemId": item["instanceId"],
                "characterId": item["characterId"],
                "membershipType": mtype,
            },
        )
        self._bust_cache()

    def transfer_to_character(self, item: dict, character_id: str) -> None:
        mtype, _ = self.membership()
        self._post(
            "/Destiny2/Actions/Items/TransferItem/",
            {
                "itemReferenceHash": item["hash"],
                "stackSize": 1,
                "transferToVault": False,
                "itemId": item["instanceId"],
                "characterId": character_id,
                "membershipType": mtype,
            },
        )
        self._bust_cache()

    def equip(self, item: dict, character_id: str) -> None:
        mtype, _ = self.membership()
        self._post(
            "/Destiny2/Actions/Items/EquipItem/",
            {
                "itemId": item["instanceId"],
                "characterId": character_id,
                "membershipType": mtype,
            },
        )
        self._bust_cache()

    # -- sockets (weapon perks / subclass builds) ---------------------------
    def instance_sockets(self) -> tuple[dict, dict]:
        """Return (sockets_by_instance, reusable_plugs_by_instance)."""
        data = self.profile([305, 310])
        comps = data.get("itemComponents", {})
        sockets = comps.get("sockets", {}).get("data", {})
        reusable = comps.get("reusablePlugs", {}).get("data", {})
        return sockets, reusable

    def insert_plug_free(self, item_instance_id, character_id, socket_index, plug_hash) -> None:
        mtype, _ = self.membership()
        self._post(
            "/Destiny2/Actions/Items/InsertSocketPlugFree/",
            {
                "itemId": item_instance_id,
                "plug": {
                    "plugItemHash": plug_hash,
                    "socketArrayType": 0,
                    "socketIndex": socket_index,
                },
                "characterId": character_id,
                "membershipType": mtype,
            },
        )
        self._bust_cache()

    # -- name tables (activities, milestones) + public milestones -----------
    def _name_table(self, table: str) -> dict[str, str]:
        if table in self._name_tables:
            return self._name_tables[table]
        cache = DATA_DIR / f"destiny_names_{table}.json"
        if cache.exists() and (time.time() - cache.stat().st_mtime) < _MANIFEST_MAX_AGE:
            self._name_tables[table] = json.loads(cache.read_text("utf-8"))
            return self._name_tables[table]
        import requests

        manifest = self._get("/Destiny2/Manifest/", auth=False)
        path = manifest["jsonWorldComponentContentPaths"]["en"][table]
        full = requests.get("https://www.bungie.net" + path, timeout=120).json()
        names = {
            h: d.get("displayProperties", {}).get("name", "")
            for h, d in full.items()
            if d.get("displayProperties", {}).get("name")
        }
        cache.write_text(json.dumps(names), "utf-8")
        self._name_tables[table] = names
        return names

    def activity_name(self, activity_hash) -> str:
        return self._name_table("DestinyActivityDefinition").get(str(activity_hash), "")

    def milestone_name(self, milestone_hash) -> str:
        return self._name_table("DestinyMilestoneDefinition").get(str(milestone_hash), "")

    def public_milestones(self) -> dict:
        return self._get("/Destiny2/Milestones/", auth=False)


def _unwrap(resp) -> dict:
    try:
        payload = resp.json()
    except Exception:  # noqa: BLE001
        raise BungieError(f"Bungie returned non-JSON (HTTP {resp.status_code}).")
    if payload.get("ErrorCode", 1) != 1:
        raise BungieError(payload.get("Message", f"Bungie error {payload.get('ErrorCode')}"))
    return payload.get("Response", {})
