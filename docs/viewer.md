# Compare layouts offline

From a checkout or unpacked source archive, run the viewer with Python 3.12
or newer. Open the resulting HTML file in a modern browser with JavaScript
enabled. The file contains the diagrams and their data, including buffer
names and assumptions. It needs no network connection or server.

```sh
python -m viewer --output pipeline.html
```

The example loads the [pipeline](../examples/instance.json) and its
[baseline](../examples/baseline.json), then runs two-stack placement. Select
**encode** to see its start move from offset 7 to 0. Decode stops at tick 2,
so the selected layout can reuse those bytes. The pool shrinks from 9 to
7 bytes. Toggle **Keep decode live one more tick** to recheck both layouts
with decode ending at tick 3. The red hatching marks the failing intersection
at bytes `[0, 2)` over ticks `[2, 3)`. The baseline still passes.

## Load your layouts

```sh
python -m arenaplan plan --instance examples/instance.json --baseline examples/baseline.json --two-stack --two-stack-max-objects 3 --json > result.json
python -m viewer --instance examples/instance.json --baseline examples/baseline.json --selected result.json --output comparison.html
```

Each layout can be a [placement array](planning.md#input-format) or a result
containing one in `placement`. The generator runs ArenaPlan's placement
checker on both and recomputes extents. It ignores report metadata. Use
`arenaplan verify` for replay of a saved claim. Layouts with checker
findings can still be drawn if all rows have known identities and pools
and well-formed addresses. A successful HTML export alone says nothing
about feasibility or optimality.

## Read the comparison

- Each pool has matching byte and time scales for both layouts. Gray stripes
  mark reservations. White cells have no timed use shown. **Show full
  capacity** includes unoccupied space above the larger extent.
- Select a block in either plot or use the searchable buffer list. The
  inspector shows both addresses, direct alias relationships, allowed and
  fixed locations, lifetimes and conflict neighbors. A relation can arise
  from overlapping lifetimes, an explicit edge or both. Aliases share a
  backing by design.
- Move the tick slider between lifetime boundaries. A dot in the list marks
  each live buffer. Zero-size buffers and buffers without timed intervals
  remain in the list. They have no area on a time-by-byte plot. For explicit
  conflicts without shared ticks, red stripes mark the conflicting addresses
  during the participants' supplied lifetimes.
- For a selected aligned root, the gap runs from the closest lower end of
  a reservation or conflicting buffer in that pool (or zero) to the root's
  offset. Amber marks the part needed to round that end up to alignment.
  This local calculation does not account for moving an alias family
  together or relaxing fixed addresses. Other buffers can use those bytes
  at different times.
- Large spans may put several boundaries within one pixel. The inspector
  preserves exact integer values, even above the browser's safe numeric
  range.
