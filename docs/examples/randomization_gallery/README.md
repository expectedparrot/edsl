# Survey randomization gallery

The canonical tutorial is
[`randomization_visual_tutorial.mdx`](../../en/latest/guides/randomization_visual_tutorial.mdx).
Its diagrams and the standalone HTML gallery are generated from real EDSL objects,
using the survey and machine renderers. The HTML embeds its PNGs and downloadable
Python/Mermaid source and works offline.

From the repository root, using this checkout's Python environment:

```bash
# Renderer dependencies, in addition to EDSL's dependencies:
python -m pip install pydot pillow
# Also install Graphviz using your operating system's package manager.
PYTHONPATH=. python docs/examples/randomization_gallery/build.py
```

The default output is `docs/assets/randomization/`. Use `--output DIRECTORY` for
scratch rendering. Open `gallery.html` in a browser. The generator constructs
objects, verifies Survey serialization round trips, and renders diagrams; it does
not run interviews, execute state commands, contact providers, or upload anything.

Edit the examples in `build.py` and layout in `template.html`, then regenerate the
assets. If an example changes, update its tutorial code and explanation too.
Use `mint validate` from `docs/` to check the documentation.

The rendered assets use fixed illustrative state IDs for stable diagrams.
Downloaded Python examples create fresh state identities; save the Survey and
preserve its backend when resuming a real study. The gallery is a design reference,
not a deployment or proof of balance in completed responses.
