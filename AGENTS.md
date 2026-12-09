# Working rules

- One author. No co-author trailers, session links or tool attribution in any commit, PR or doc.
- A finding has a standing: measured here (with the date and the tool), manual, or prototype.
  A number from the prototype is a lead, never a result.
- Write the check before the run and say what would fail it. Break a new check on purpose once.
- Electrical timing is not optical proof. Bench is not water. Say which one a number is.
- Plain words, no emojis. Docs change in the same commit as the code.
- The core runs on Python 3.10+ with the standard library and pyserial. Heavier parts are optional.
- Changes land as pull requests, squash-merged when the tests pass.
- Never drive the camera trigger or strobe pins from 3.3 V.
