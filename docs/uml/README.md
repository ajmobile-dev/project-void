# UML of Project Void

- `project-void.drawio`: all 13 diagrams, editable in draw.io (one page each).
- `*.svg`: the same diagrams as images.
- `build_uml.py`: rebuilds both. It reads class members from the source and the tables from `memory_schema.json`, so run it after changing a class. Needs Graphviz (`dot`). Edits made in draw.io are overwritten by a rebuild.
