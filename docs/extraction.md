# From an ODX/MCD database to a profile

Rust is only used for the extraction. You need databases you are entitled to use.

## Compatibility of mcd-diag-rs

Tested with [mcd-diag-rs](https://github.com/bri3d/mcd-diag-rs) v0.6.2, commit `3c4306121611e7baa78caecf4b89dd273719114b`,
and one PIWIS project:

| | Result |
|---|---|
| Unmodified | Not compatible: 148 errors, no section files |
| With `patches/mcd-diag-rs-3c43061.patch` | Exit code 0, 74 base variants, no errors or warnings |
| Objects of the examined ECU pool | 2718 of 2807 readable |

The 89 unreadable objects have the types 0x0197, 0x01A0, 0x01A3, 0x01AC and 0x031E, presumably states and sub-components.
The layout differences were derived from the data: a field is accepted when all objects of a type are consumed exactly.
The meaning of six bytes behind parameter flag 0x40 is unknown; they are kept raw.

The patch reads additional reference maps, the lists of pre-conditions for table rows, values of NRC constants (type 0x00FA), and
adds the command `dump-json`, which writes every object of a pool as one JSON line.

## Steps

```sh
git clone https://github.com/bri3d/mcd-diag-rs && cd mcd-diag-rs
git checkout 3c4306121611e7baa78caecf4b89dd273719114b
git apply ../ecu-in-the-loop/patches/mcd-diag-rs-3c43061.patch
cargo build --release -p mcd-cli
```

Dump the base variant pool and every pool it refers to, then build the catalogue. `mcd-extract dump-json --help` lists the options.

```sh
python tools/build_catalogue.py DUMPS BASE_POOL private/knowledge/v003 \
  --profile private/profiles/my_ecu --profile-id my_ecu --name "My ECU" --routing routing.json
```

A usable profile also needs `start.dbc` and scripts in `scripts/emulation`.

## What the catalogue contains

`variants.json`, `services.json`, `dtcs.json`, `open.json` and `manifest.json` with hashes.

- Variants stay separate. Inherited services are resolved per variant, minus the ones a variant excludes.
- Every definition names its pool and object. Status: `source_verified`, `inferred`, `bench_verified` or `unknown`.
- What the source does not state is null and listed in `open.json`. Fields whose layout depends on the data are shown as hex.
- For trouble codes the database key, the SAE code and the bytes on the wire are separate values. The wire value stays null
  until a trace confirms it.
