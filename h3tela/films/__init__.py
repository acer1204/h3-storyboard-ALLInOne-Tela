"""Film pipelines. The prompt engine imports this package when it starts; the import registers them."""
from __future__ import annotations

try:
    from ..prompts.engine import register_pipeline
except ModuleNotFoundError as error:                  # md and packs also work without the prompt engine
    if error.name != "h3tela.prompts.engine":
        raise
else:
    from . import replace, story

    register_pipeline("story_film", story.run)
    register_pipeline("replace_film", replace.run)
