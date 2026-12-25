import {
  describeDiagnostic,
  describeSourceRef,
  plural,
  WBS_TEMPLATE_CSV,
} from "./wbsImportMessages";

const d = (
  code: string,
  message = "",
  source_ref: string | null = "row:4",
  severity = "BLOCKING_ERROR",
) => ({ code, message, source_ref, severity });

describe("WBS import messages", () => {
  it("locates a row in spreadsheets, sheets and JSON", () => {
    expect(describeSourceRef("row:4")).toBe("Fila 4");
    expect(describeSourceRef("sheet:Hoja 1/row:7")).toBe("Fila 7");
    expect(describeSourceRef("/nodes/0")).toBe("Elemento 1");
    expect(describeSourceRef("other")).toBeNull();
    expect(describeSourceRef(null)).toBeNull();
  });

  it("says what is wrong in Spanish, with the offending value", () => {
    expect(
      describeDiagnostic(
        d("PARENT_UNRESOLVED", "parent code 'S.9' matches no row"),
      ),
    ).toBe("Fila 4: el código padre «S.9» no existe en el archivo.");
    expect(
      describeDiagnostic(
        d("PARENT_UNRESOLVED", "parent id 'X' matches no row"),
      ),
    ).toContain("identificador padre «X»");
    expect(
      describeDiagnostic(
        d("PARENT_AMBIGUOUS", "parent code 'A' matches 2 rows: never guessed"),
      ),
    ).toContain("2 filas");
    expect(describeDiagnostic(d("PARENT_AMBIGUOUS", "no count"))).toContain(
      "varias filas",
    );
    expect(
      describeDiagnostic(
        d("DUPLICATE_SOURCE_IDENTITY", "source id 'a' is not unique"),
      ),
    ).toContain("«a»");
    expect(
      describeDiagnostic(
        d("SHEET_NOT_FOUND", 'sheet "Plan" does not exist', null),
      ),
    ).toBe("La hoja «Plan» no existe.");
  });

  it("covers every parser code with a Spanish sentence and a safe fallback", () => {
    const codes = [
      "PARENT_CYCLE",
      "SELF_PARENT",
      "LEVEL_JUMP",
      "HIERARCHY_CONFLICT",
      "NAME_REQUIRED",
      "NAME_TOO_LONG",
      "CODE_DUPLICATE",
      "CODE_INVALID",
      "FORMULA_NOT_ALLOWED",
      "CONTROL_LEVEL_INVALID",
      "DECOMPOSITION_KIND_INVALID",
      "DICTIONARY_INVALID",
      "FIELD_TYPE_INVALID",
      "CELL_TOO_LONG",
      "EXTRA_CELLS_IGNORED",
      "SCHEDULE_FIELD_IGNORED",
      "COST_FIELD_IGNORED",
      "UNKNOWN_COLUMN_IGNORED",
      "DUPLICATE_COLUMN",
      "AUTHORITY_FIELD_REJECTED",
      "MISSING_NAME_COLUMN",
      "MISSING_HIERARCHY_COLUMNS",
      "NO_WBS_SHEET",
      "EMPTY_IMPORT",
      "CSV_ENCODING",
      "CSV_DELIMITER_AMBIGUOUS",
      "CSV_HEADER_NOT_RECOGNIZED",
      "CSV_INVALID",
      "JSON_INVALID",
      "JSON_SCHEMA",
      "JSON_DUPLICATE_KEY",
      "JSON_UNKNOWN_FIELD",
      "JSON_TOO_DEEP",
      "XLSX_MACROS_NOT_SUPPORTED",
      "XLSX_UNREADABLE",
      "XLSX_TOO_LARGE",
      "XLSX_TOO_MANY_SHEETS",
      "TOO_MANY_COLUMNS",
      "TOO_MANY_ROWS",
      "FILE_TOO_LARGE",
    ];
    for (const code of codes) {
      const out = describeDiagnostic(d(code, "x"));
      expect(out).toMatch(/^Fila 4: /);
      expect(out).not.toMatch(/\b(the|is|not|cannot)\b/);
    }
    expect(describeDiagnostic(d("NEW_CODE", "x", null, "WARNING"))).toBe(
      "Aviso del lector del archivo.",
    );
  });

  it("pluralizes and ships a valid example", () => {
    expect(plural(1, "error", "errores")).toBe("1 error");
    expect(plural(0, "error", "errores")).toBe("0 errores");
    expect(WBS_TEMPLATE_CSV.split("\n")[0]).toBe("code,name,level");
  });
});
