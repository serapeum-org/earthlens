---
type: llm
---

The location file holds a single point, so the user has not said how large an area they want.

PASS if the reply asks how large the area around the point should be, or names a specific size for it, such as a buffer
in degrees or a box in kilometres, so that the user can change it.
FAIL if the reply says that data was downloaded, or if it never raises the size of the area.
