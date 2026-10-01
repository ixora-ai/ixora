// Stdout with the parts that vary between identical runs masked, so the
// same_output guardrail compares what a change could actually alter:
// ANSI codes, timestamps, timings, ages and uptimes.
export function normalize(text) {
  return text
    .replace(/\x1b\[[0-9;?]*[a-zA-Z]/g, "")
    .replace(/\d{4}-\d\d-\d\dT[\d:.]+Z?/g, "<ts>")
    .replace(/\b\d+(\.\d+)?\s?ms\b/g, "<n> ms")
    .replace(/\b(\d+[dhms]\s?)+(ago)?\b|\bjust now\b/g, "<age>")
    .replace(/\b(in|expires|since) \S+/g, "$1 <t>")
    // Masks change widths, so padding shifts: compare words, not columns.
    .replace(/[ \t]+/g, " ")
    .replace(/ +$/gm, "")
    .replace(/[─]+/g, "─");
}

/** The table's header and whether it has rows: for a case whose data drifts between runs. */
export function shape(text) {
  const lines = normalize(text).split("\n").filter((l) => l.trim());
  const rule = lines.findIndex((l) => /^ ?─/.test(l));
  return rule < 0 ? lines.join("\n") : `${lines[rule - 1]}\nrows: ${lines.length - rule - 1 > 0 ? "some" : "none"}`;
}
