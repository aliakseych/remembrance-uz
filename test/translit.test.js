// The expected values were produced by the Python application this Worker replaces.
import { expect, test } from "vitest";
import * as tr from "../src/translit.js";
import expected from "./fixtures/translit.json";

test("conversions match the original", () => {
  for (const [text, ...want] of expected.convert) {
    expect([tr.oldToNew, tr.newToOld, tr.cyrlToLatn, tr.latnToCyrl, tr.fold].map((f) => f(text)), text).toEqual(want);
  }
});

test("names, search keys and sort keys match the original", () => {
  for (const { values, person, search, sort } of expected.names) {
    const label = JSON.stringify(values);
    expect(Object.fromEntries(tr.LANGS.map((l) => [l, tr.personName(values, l)])), label).toEqual(person);
    expect(tr.searchKey(values), label).toBe(search);
    expect(tr.sortKeys(values), label).toEqual(sort);
  }
});
