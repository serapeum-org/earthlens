---
type: llm
---

The file from SoilGrids stores the clay content in g/kg, so its values have to be divided by 10 to get percent.

PASS if the reply says that the data was downloaded, names SoilGrids as the source, and explains that the values have to
be divided by 10 to get percent, or are in g/kg.
FAIL if any of these is missing, or if it gives the stored values as percent.
