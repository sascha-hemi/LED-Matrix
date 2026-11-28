"""Vorlage für neue Plugins (``pixelwand plugin new``)."""

from __future__ import annotations

import re
from pathlib import Path

MANIFEST = """[plugin]
id          = "{plugin_id}"
name        = "{name}"
version     = "0.1.0"
api         = ">=1.0,<2.0"
description = "Kurze Beschreibung"
authors     = []
license     = "MIT"
categories  = ["animation"]
min_canvas  = [32, 32]

[permissions]
network = []
homeassistant = {{ read = [] }}

[[components]]
type = "scene"
id = "example"
entry = "{module}:ExampleScene"
description = "Beispielszene"
"""

SCENE = '''"""Beispielszene: wandernder Farbverlauf."""

import numpy as np
from pydantic import Field

from pixelwand_sdk import Canvas, ComponentConfig, Scene, hsv_to_rgb


class ExampleConfig(ComponentConfig):
    speed: float = Field(0.2, ge=0, le=5)


class ExampleScene(Scene):
    Config = ExampleConfig

    def setup(self) -> None:
        width, height = self.ctx.size
        ys, xs = np.mgrid[0:height, 0:width].astype(np.float32)
        self._hue = (xs + ys) / (width + height)

    def render(self, canvas: Canvas, t: float, dt: float) -> None:
        canvas.pixels[:] = hsv_to_rgb(self._hue + t * self.config.speed, 1.0, 1.0)
'''

README = """# {name}

Plugin für pixelwand.

```bash
pixelwand plugin validate .
pixelwand plugin install .
pixelwand plugin pack .
```

In `scenes.yaml`:

```yaml
scenes:
  beispiel: {{ type: {plugin_id}/example }}
```
"""


def create_plugin(directory: Path, plugin_id: str, name: str) -> None:
    if not re.fullmatch(r"[a-z0-9]+([.-][a-z0-9]+)*", plugin_id):
        raise ValueError("Die ID darf nur Kleinbuchstaben, Ziffern, Punkte und Bindestriche enthalten")
    if directory.exists() and any(directory.iterdir()):
        raise FileExistsError(f"{directory} ist nicht leer")
    module = re.sub(r"[^a-z0-9]", "_", plugin_id.rsplit(".", 1)[-1])
    package = directory / "src" / module
    package.mkdir(parents=True)
    (directory / "assets").mkdir()
    (directory / "plugin.toml").write_text(
        MANIFEST.format(plugin_id=plugin_id, name=name, module=module), encoding="utf-8"
    )
    (package / "__init__.py").write_text(SCENE, encoding="utf-8")
    (directory / "README.md").write_text(README.format(plugin_id=plugin_id, name=name), encoding="utf-8")
