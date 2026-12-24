"""Builds a diagnostic catalogue and an ECU profile from JSON dumps of ODX/MCD pools.

    python tools/build_catalogue.py DUMPS BASE_POOL OUT [--profile FOLDER --profile-id ID --name NAME] [--routing FILE]

DUMPS holds one `<pool>.ndjson` per pool, written by `mcd-extract dump-json` (see docs/extraction.md).
Every definition keeps its pool and object id. What the source does not state is null and listed in the report.
"""
import argparse
import hashlib
import json
from pathlib import Path


class Pools:
    def __init__(self, folder):
        self.folder, self.cache = Path(folder), {}

    def pool(self, name):
        if name not in self.cache:
            path = self.folder / f"{name}.ndjson"
            rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
            self.cache[name] = {r["id"]: r.get("value") for r in rows if r["id"]}
            self.cache[name][None] = [r.get("value") for r in rows]
            self.cache[name]["#errors"] = sum("error" in r for r in rows)
        return self.cache[name]

    def get(self, ref):
        return self.pool(ref["pool_id"]).get(ref["object_id"]) if ref and ref["pool_id"] else None

    def layer(self, name):
        return next((v for v in self.pool(name)[None] if isinstance(v, dict) and v.get("#OBJECT_TYPE") == "DB_LAYER_DATA"
                     and v["mcd_location_type"] != "eECU_VARIANT"), None)


def value(v):
    return v["value"] if isinstance(v, dict) else None


def source(ref):
    return {"pool": ref["pool_id"], "object": ref["object_id"]}


class Builder:
    def __init__(self, pools):
        self.p, self.open = pools, []

    # Values -------------------------------------------------------------------
    def texttable(self, dop):
        out = []
        for s in ((dop["compu_method"] or {}).get("compu_internal_to_phys") or {}).get("compu_scales") or []:
            low, high = (value((s.get(k) or {}).get("mcd_value")) for k in ("lower_limit_as_coded_value", "upper_limit_as_coded_value"))
            text = value(s.get("compu_const"))
            if text is not None and low is not None:
                out.append((low, low if high is None else high, text))
        return out

    def scaling(self, dop):
        """Physical = factor * coded + offset. None if the method is something else."""
        method = dop["compu_method"] or {}
        if method.get("compu_category") in (None, "eIDENTICAL", "eTEXTTAB"):
            return 1, 0
        scales = (method.get("compu_internal_to_phys") or {}).get("compu_scales") or []
        c = scales[0]["compu_rational_coeffs"] if method["compu_category"] == "eLINEAR" and len(scales) == 1 else None
        num, den = (c.get("numerator") or [], c.get("denominator") or [1.0]) if c else ([], [])
        if not 1 <= len(num) <= 2 or len(den) != 1 or not den[0]:
            return None
        return (num[1] if len(num) > 1 else 0) / den[0], num[0] / den[0]

    def simple(self, name, coded, dop, byte, bit):
        """One field in the format of ecu_loop.profile.decode."""
        kind, bits = coded["base_data_type"], coded.get("bit_length")
        fixed = coded["type"] == "eSTANDARD_LENGTH_TYPE"
        f = {"name": name, "byte": byte, "status": "source_verified"}
        if kind in ("eDB_ASCIISTRING", "eDB_BYTEFIELD", "eDB_UNICODE2STRING") or not fixed:
            f["kind"] = "ascii" if kind == "eDB_ASCIISTRING" else "hex"
            if fixed:
                f["length"] = bits
            if coded["type"] == "eLEADING_LENGTH_INFO_TYPE":
                f["note"] = f"starts with a length field of {bits} bits"
            return f
        if kind not in ("eDB_UINT32", "eDB_INT32") or coded["encoding"] not in ("eNONE", "e2C") or (coded.get("bit_mask") or {}).get("hex"):
            return f | {"kind": "hex", "length": -(-(bits + bit) // 8) * 8, "note": f"{kind} {coded['encoding']}, not decoded"}
        f |= {"kind": "int" if kind == "eDB_INT32" else "uint", "length": bits, "order": "big" if coded["is_high_low_byte_order"] else "little"}
        if bit:
            f["bit"] = bit
        if dop:
            scale = self.scaling(dop)
            if scale is None:
                f["note"] = f"{dop['compu_method']['compu_category']} not converted, raw value"
            else:
                if scale != (1, 0):
                    f["factor"], f["offset"] = scale
                if unit := self.p.get(dop.get("units_ref")):
                    f["unit"] = unit.get("display_name") or unit.get("long_name") or ""
            if (dop["compu_method"] or {}).get("compu_category") == "eTEXTTAB":
                table = self.texttable(dop)
                f["choices"] = {str(v): t for a, b, t in table if b - a < 64 for v in range(a, b + 1)}
                if wide := [{"from": a, "to": b, "text": t} for a, b, t in table if b - a >= 64]:
                    f["ranges"] = wide
        return f

    # Structures ---------------------------------------------------------------
    def dop_fields(self, ref, name, byte, bit, where):
        dop = self.p.get(ref)
        if not dop:
            self.open.append(f"{where}: data object {ref and ref['object_id']} not readable")
            return [{"name": name, "kind": "hex", "byte": byte, "status": "unknown", "note": "definition not readable"}]
        kind = dop["#OBJECT_TYPE"]
        if kind == "DB_DOP_SIMPLE_BASE":
            return [self.simple(name, dop["diag_coded_type"], dop, byte, bit) | {"source": source(ref)}]
        if kind == "MCD_DB_PARAMETER_STRUCTURE":
            return self.parameters(dop.get("parameters") or [], byte, where)
        self.open.append(f"{where}: {kind} depends on the data and is shown as hex")
        return [{"name": name, "kind": "hex", "byte": byte, "status": "unknown", "note": f"{kind}, layout depends on the data", "source": source(ref)}]

    def parameters(self, params, base, where):
        out, end = [], base
        for p in params:
            name = p["long_name"] or p["short_name"]
            if p["is_byte_pos_available"]:
                byte = base + p["byte_position"]
            elif end is None:
                self.open.append(f"{where}: position of {name} depends on the data")
                out.append({"name": name, "kind": "hex", "byte": 0, "status": "unknown", "note": "position depends on the data"})
                continue
            else:
                byte = end
            kind = p["mcd_parameter_type"]
            if kind == "eTABLE_STRUCT" and (row := self.row(p["table_ref"], self.keys.get(p["key_param_short_name"]))):
                fields = self.row_fields(row, byte, where)
            elif kind == "eTABLE_KEY":
                self.keys[p["short_name"]] = p.get("string")
                coded = (self.p.get((self.p.get(p.get("table_ref")) or {}).get("dop_simple_ref")) or {}).get("diag_coded_type")
                fields = [self.simple(name, coded, None, byte, p["bit_position"])] if coded else []
            elif p.get("db_object_ref"):
                fields = self.dop_fields(p["db_object_ref"], name, byte, p["bit_position"], where)
            elif p.get("diag_coded_type"):
                fields = [self.simple(name, p["diag_coded_type"], None, byte, p["bit_position"])]
            else:
                self.open.append(f"{where}: {name} ({kind}) has no data type")
                fields = []
            if kind == "eRESERVED":
                fields = [f | {"reserved": True} for f in fields]
            out += fields
            ends = [f["byte"] + -(-(f["length"] + f.get("bit", 0)) // 8) if f.get("length") else None for f in fields]
            end = None if None in ends else max([end or 0, *ends])
        return out

    def row(self, table_ref, short_name):
        table = self.p.get(table_ref)
        entry = next((e for e in (table or {}).get("table_key_map", []) if e["reference"].get("short_name") == short_name), None)
        return entry and {"key": entry["map_key"], "ref": entry["reference"], "value": self.p.get(entry["reference"]), "table": table}

    def row_fields(self, row, byte, where):
        p = (row["value"] or {}).get("parameter") or {}
        return self.dop_fields(p.get("db_object_ref"), p.get("long_name") or row["key"], byte, 0, where) if p.get("db_object_ref") else []

    # Services -----------------------------------------------------------------
    def request(self, ref, where):
        """Constant request bytes, the identifier behind the table key and the fields the tester has to fill in."""
        req = self.p.get(ref)
        if not req:
            self.open.append(f"{where}: request not readable")
            return None
        data, needs, row = {}, [], None
        for p in req.get("request_parameters") or []:
            name, kind, at = p["long_name"] or p["short_name"], p["mcd_parameter_type"], p["byte_position"]
            coded, number = p.get("diag_coded_type"), None
            if kind == "eTABLE_KEY":
                self.keys[p["short_name"]] = p.get("string")
                row = self.row(p.get("table_ref"), p.get("string"))
                dop = row and self.p.get(row["table"].get("dop_simple_ref"))
                if dop:
                    coded = dop["diag_coded_type"]
                    number = next((a for a, b, t in self.texttable(dop) if t == row["key"] and a == b), None)
            elif kind == "eCODED_CONST":
                number = value(p.get("default_mcd_value"))
            elif kind == "ePHYS_CONST" and (dop := self.p.get(p.get("db_object_ref"))) and dop["#OBJECT_TYPE"] == "DB_DOP_SIMPLE_BASE":
                coded, phys = dop["diag_coded_type"], value(p.get("default_mcd_value"))
                number = next((a for a, b, t in self.texttable(dop) if t == phys and a == b), None)
                if number is None and dop["compu_method"]["compu_category"] == "eIDENTICAL" and str(phys).isdigit():
                    number = int(phys)
            bits = (coded or {}).get("bit_length")
            if isinstance(number, int) and p["is_byte_pos_available"] and bits and bits % 8 == 0 and not p["bit_position"]:
                data |= dict(enumerate(number.to_bytes(bits // 8, "big"), at))
            else:
                needs.append(p)
        prefix = bytes(data[i] for i in range(len(data))) if set(data) == set(range(len(data))) else None
        fields = self.parameters(needs, 0, where) if needs else []
        return {"prefix": prefix, "fields": fields, "row": row, "complete": prefix is not None and not fields}

    def service(self, name, ref, variant, origin):
        obj, where = self.p.get(ref), f"{variant} {name}"
        if not obj or obj["#OBJECT_TYPE"] != "MCD_DB_SERVICE":
            if not obj:
                self.open.append(f"{where}: service not readable")
            return None
        c = obj["data_primitive"]["diag_com_primitive"]
        self.keys = {}
        req = self.request(c.get("request_ref"), where)
        if not req:
            return None
        head = req["prefix"] or b""
        out = {"variant": variant, "name": name, "long_name": c["long_name"], "description": c["description"], "semantic": c["semantic"],
               "sid": f"0x{head[0]:02X}" if head else None, "request": head.hex(" ").upper() or None, "request_fields": req["fields"],
               "allowed_states": sorted({s["name"] for s in c["ecu_state_ref_collection"]}), "inherited_from": origin if origin != variant else None,
               "source": source(ref), "status": "source_verified"}
        if req["row"]:
            out["row"] = {"key": req["row"]["key"], "source": source(req["row"]["ref"])}
        if head and head[0] in (0x22, 0x2E, 0x2F) and len(head) >= 3:
            out["did"] = f"0x{head[1:3].hex().upper()}"
        if head and head[0] == 0x31 and len(head) >= 4:
            out["routine"], out["subfunction"] = f"0x{head[2:4].hex().upper()}", head[1]
        responses = c["positive_response_ref_collection"]
        response = self.p.get(responses[0]["reference"]) if responses else None
        if response:
            skip = 3 if "did" in out else 4 if "routine" in out else 1
            fields = self.parameters(response["response_parameters"] or [], 0, where)
            out["response_fields"] = [f | {"byte": f["byte"] - skip} for f in fields if f["byte"] >= skip and not f.get("reserved")]
        return out

    def effective(self, layer, variant):
        """Own services plus those of all parents, minus the ones the variant removes."""
        found = {c["map_key"]: (c["reference"]["attrib_obj_ref"], variant) for c in layer["diag_com_refs"]}
        removed = {m["map_key"]: set(m["strings"]) for m in layer["not_inherited_diag_coms_map"]}
        for parent in layer["parent_layers_vector"]:
            if up := self.p.layer(parent):
                for name, item in self.effective(up, up["layer_id"]).items():
                    if name not in removed.get(parent, ()):
                        found.setdefault(name, item)
        return found

    def dtcs(self, layer, variant, base):
        dop_ref = next((d["reference"] for d in layer["dop_refs_map"] if d["map_key"] in layer["dtc_dops"]), None)
        dop = self.p.get(dop_ref)
        if not dop:
            self.open.append(f"{variant}: no readable fault memory definition")
            return []
        coded = dop["diag_coded_type"]
        direct = dop["compu_method"]["compu_category"] == "eIDENTICAL" and coded["bit_length"] == 24 and coded["is_high_low_byte_order"]
        out = []
        for e in dop["diag_trouble_codes_ref_map"]:
            d = self.p.get(e["reference"]) or {}
            if e["map_key"] == 0xFFFFFF:
                continue
            out.append({"variant": variant, "mcd_key": f"0x{e['map_key']:06X}", "sae": d.get("long_name"), "text": d.get("description"), "level": d.get("level"),
                        "uds_wire_code": None, "uds_wire_candidate": f"0x{e['map_key']:06X}" if direct else None,
                        "wire_reason": "24-bit big-endian code with identical conversion; not yet seen on the wire" if direct else None,
                        "source": source(e["reference"]), "status": "source_verified" if d else "unknown"})
        return out


def build(pools, base_pool):
    b = Builder(pools)
    layers = [v for v in pools.pool(base_pool)[None] if isinstance(v, dict) and v.get("#OBJECT_TYPE") == "DB_LAYER_DATA"]
    layers.sort(key=lambda x: (x["mcd_location_type"] != "eECU_BASE_VARIANT", x["layer_id"]))
    cat = {"variants": [], "services": [], "dtcs": []}
    for layer in layers:
        name = layer["layer_id"]
        ecu = pools.get(layer.get("ecu_variant_ref") or layer.get("ecu_base_variant_ref")) or {}
        patterns = [{m["response_parameter_name"]: m["expected_value_string"] for m in x["matching_parameters"]} for x in ecu.get("matching_patterns") or [] if x.get("matching_parameters")]
        cat["variants"].append({"id": name, "kind": layer["mcd_location_type"], "parents": layer["parent_layers_vector"], "patterns": patterns})
        cat["dtcs"] += b.dtcs(layer, name, base_pool)
        for key, (ref, origin) in sorted(b.effective(layer, name).items()):
            if s := b.service(key, ref, name, origin):
                cat["services"].append(s)
    cat["open"] = sorted(set(b.open))
    return cat


GROUPS = {"CURRENTDATA": "Measurements", "IDENTIFICATION_READ": "Identification", "IDENTIFICATION": "Identification", "IDENTIFICATION_WRITE": "Identification"}
KEEP = ("name", "kind", "byte", "bit", "length", "order", "factor", "offset", "unit", "choices", "note", "status")


def slim(fields):
    return [{k: f[k] for k in KEEP if f.get(k) not in (None, "")} for f in fields]


def profile(cat, profile_id, name, transport):
    """The part of the catalogue the app needs, one entry per variant and identifier."""
    dids, routines = {}, {}
    for s in cat["services"]:
        label = (s.get("row") or {}).get("key") or s["long_name"] or s["name"]
        src = f"{s['source']['pool']} · {s['source']['object']}"
        if s["sid"] == "0x22" and "did" in s:
            dids.setdefault((s["variant"], s["did"]), {"id": s["did"], "variant": s["variant"], "name": label, "group": GROUPS.get(s["semantic"], "Coding"),
                                                       "fields": slim(s.get("response_fields") or []), "status": s["status"], "source": src})
        if s["sid"] in ("0x31", "0x2F") and s["request"]:
            number = s.get("routine") or s["did"]
            item = routines.setdefault((s["variant"], s["sid"], number), {"id": number, "variant": s["variant"], "name": label, "actions": [], "status": s["status"], "source": src})
            sub = s.get("subfunction") if "routine" in s else None
            verb = {1: "Start", 2: "Stop", 3: "Result"}.get(sub) or {"IOCONTROL_SHORT": "Activate", "IOCONTROL_RETURN": "Return control", "IOCONTROL_FREEZE": "Freeze"}.get(s["semantic"], s["long_name"])
            item["actions"].append({"label": verb, "request": s["request"], "fields": slim(s["request_fields"])})
    for s in cat["services"]:
        if s["sid"] == "0x2E" and (d := dids.get((s["variant"], s.get("did")))):
            d["writable"] = True
    names = {v["id"]: v for v in cat["variants"]}
    return {"id": profile_id, "name": name, "transport": transport, "variants": [{"id": v, "name": v} for v in names],
            "dids": list(dids.values()), "routines": list(routines.values()),
            "dtcs": [{"wire": d["uds_wire_candidate"], "variant": d["variant"], "sae": d["sae"], "text": d["text"], "status": "inferred", "source": f"{d['source']['pool']} · {d['source']['object']}"} for d in cat["dtcs"]],
            "checks": [], "findings": []}


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("dumps"), a.add_argument("base_pool"), a.add_argument("out")
    a.add_argument("--profile"), a.add_argument("--profile-id"), a.add_argument("--name", default=""), a.add_argument("--routing")
    a = a.parse_args()
    pools = Pools(a.dumps)
    cat = build(pools, a.base_pool)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    hashes = {}
    for key, rows in cat.items():
        text = json.dumps(rows, ensure_ascii=False, indent=1) + "\n"
        (out / f"{key}.json").write_text(text, encoding="utf-8", newline="\n")
        hashes[f"{key}.json"] = hashlib.sha256(text.encode()).hexdigest()
    used = {n: {"dump_sha256": hashlib.sha256((pools.folder / f"{n}.ndjson").read_bytes()).hexdigest(), "unreadable_objects": p["#errors"]}
            for n, p in sorted(pools.cache.items()) if (pools.folder / f"{n}.ndjson").exists()}
    (out / "manifest.json").write_text(json.dumps({"schema": "1", "base_pool": a.base_pool, "sections": hashes, "pools": used}, indent=1), encoding="utf-8")
    transport = {"request_id": None, "response_id": None, "extended": False, "bitrate": 500000, "status": "unknown"}
    if a.routing:
        route = json.loads(Path(a.routing).read_text(encoding="utf-8"))["addresses"][a.base_pool.split("@")[-1].rsplit(".", 1)[0]]
        transport |= {"request_id": route["tx"], "response_id": route["rx"], "extended": int(route["tx"], 16) > 0x7FF, "status": "source_verified"}
    if a.profile:
        folder = Path(a.profile)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "profile.json").write_text(json.dumps(profile(cat, a.profile_id, a.name, transport), ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print({k: len(v) for k, v in cat.items()}, "transport", transport)


if __name__ == "__main__":
    main()
