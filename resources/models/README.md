# Imported CC0 models

- Player: Quaternius **Casual Character**, Ultimate Modular Men Pack (24 clips).
- Pedestrians: Quaternius Animated Men and Animated Women packs (four each, 11 clips each).
- Vehicles: 18 Kenney Car Kit models, including service/racing vehicles and tractor-police.
- Street props: 9 Poly Haven scans from the Hidden Alley collection - lamp,
  hydrant, trash can, bench, utility box, road barrier, tarpaulin-covered car,
  old tyre and manhole cover. `World::placeProps()` places them along the baked
  roads rather than baking them into the scene file.
- Trees: 12 Quaternius Stylized Nature MegaKit trees: five broadleaf forms,
  four pines and three twisted coastal forms. Their different trunks and
  crowns are instanced at varied heights according to terrain and biome.
- Ground detail: two grasses, two flower groups, a fern, a flowering bush and
  three rock chunks from the same Quaternius pack. Nearby instances are streamed
  by terrain cell; rock chunks favor steep, high slopes.

These assets are dedicated to the public domain under CC0 1.0:
https://creativecommons.org/publicdomain/zero/1.0/
They can be copied, modified and redistributed, including commercially, without attribution.
Credit is retained voluntarily. See `manifest.json` for original pack pages, download locations
and SHA-256 hashes. Quaternius GLB exports were downloaded from the artist's Poly Pizza listings.
Kenney GLBs and their palette texture were extracted from the official pack ZIPs.
Quaternius nature models are extracted from the free Standard pack ZIP with
`tools/import_quaternius_nature.py`; `source_sha256` records the ZIP and `sha256`
the committed GLB. Older Poly Haven trees remain in the repository for comparison.
The model files retain all original animations. No runtime network access is required.

Kenney's original license notices are retained alongside the models. The Quaternius pack pages
linked in the manifest state CC0 and free personal/commercial use.

## Quaternius nature import

Download the free **Standard** ZIP from
https://quaternius.com/packs/stylizednaturemegakit.html and run:

    python3 tools/import_quaternius_nature.py /path/to/standard.zip

The script packs the selected glTF models into self-contained GLBs with smaller
embedded textures and updates `manifest.json`. It requires Pillow.

## Poly Haven import

`tools/import_polyhaven.py` handles the older trees and the street props, and
needs `curl`, `numpy`, `Pillow` and `gltfpack` (`npx gltfpack` works):

    python3 tools/import_polyhaven.py [--only NAME ...]

For every model it drops the ARM textures nothing here samples, resizes the
maps to 512, and simplifies the mesh with meshoptimizer down to the budget in
the script's table. The props need nothing more than that. The trees do.

### Trees

Poly Haven's trees are film-density scans - a single pine is 17 million
triangles - and their glTF exports lose the leaf cutout, which only the .blend
file wires up. The importer merges the separate alpha map into the base colour as RGBA,
switches the material to glTF MASK, and rebuilds the canopy as leaf cards.
That last step is the one that matters: a scanned canopy is half a
million individually modelled leaves, and a general-purpose simplifier thins it
by deleting whole leaves until the tree is a bare skeleton. Instead the leaf
positions and normals are sampled from the scan and replaced with a couple of
thousand textured quads, so the canopy's shape and density still come from the
scan while the triangle count comes from the budget in the script's table.

Two Poly Haven families were tried and rejected, and the table says so: the
conifers, whose "twig" texture turns out to be bark rather than needles, and
the searsias, which ship no cutout map at all. Both leave a canopy that can be
neither decimated nor rebuilt. The collection's second street lamp went the
same way: it is a wall-mounted lantern with no post, so a kerb has nothing for
it to stand on. Downloads (about 1 GB) land in a scratch directory and are not
committed.

## Runtime conversion

The loader normalizes models to one unit tall, grounds their feet/wheels, and converts
material colors to the existing renderer's display color space. Kenney car palette UVs
are sampled into vertex colors. Actors apply their physical scale at render time.
Tree placement preserves each source trunk origin and scales the tree to its
saved height. Imported materials keep their own textures now: geometry is
grouped per glTF material and drawn with that material's base colour map,
normal map and alpha cutout. Small palette atlases (Kenney's kits) are still
folded into vertex colours at load time, because their UVs address single
texels that bilinear filtering would bleed across.

`include/cgltf/cgltf.h` is cgltf v1.15, obtained from
https://github.com/jkuhlmann/cgltf/blob/v1.15/cgltf.h . Its MIT license is embedded in the header.
