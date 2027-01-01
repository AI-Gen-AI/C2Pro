/** Spanish, buyer-facing text for WBS import parser diagnostics. The API keeps its stable English code. */

export type ImportDiagnostic = {
  severity: string;
  code: string;
  message: string;
  source_ref?: string | null;
};

export function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

/** "row:4" and "sheet:Hoja1/row:4" are spreadsheet rows; "/nodes/3" is the fourth JSON element. */
export function describeSourceRef(
  ref: string | null | undefined,
): string | null {
  if (!ref) return null;
  const row = /(?:^|\/)row:(\d+)$/.exec(ref);
  if (row) return `Fila ${row[1]}`;
  const node = /^\/nodes\/(\d+)$/.exec(ref);
  if (node) return `Elemento ${Number(node[1]) + 1}`;
  return null;
}

function quoted(message: string): string {
  const match = /'([^']*)'|"([^"]*)"/.exec(message);
  return match ? (match[1] ?? match[2] ?? "") : "";
}

function count(message: string): string | null {
  return /matches (\d+) rows?/.exec(message)?.[1] ?? null;
}

function text(item: ImportDiagnostic): string {
  const value = quoted(item.message);
  const shown = value ? ` «${value}»` : "";
  switch (item.code) {
    case "PARENT_UNRESOLVED":
      return /parent id/.test(item.message)
        ? `el identificador padre${shown} no existe en el archivo.`
        : `el código padre${shown} no existe en el archivo.`;
    case "PARENT_AMBIGUOUS":
      return `el padre${shown} coincide con ${count(item.message) ?? "varias"} filas y no se puede elegir uno.`;
    case "PARENT_CYCLE":
      return "las referencias a la fila padre forman un ciclo.";
    case "SELF_PARENT":
      return "una fila no puede ser su propio padre.";
    case "LEVEL_JUMP":
      return "el nivel salta más de uno respecto a la fila anterior; falta un nivel intermedio.";
    case "HIERARCHY_CONFLICT":
      return "el código padre, el identificador padre y el nivel describen árboles distintos.";
    case "NAME_REQUIRED":
      return "falta el nombre del elemento.";
    case "NAME_TOO_LONG":
      return "el nombre es demasiado largo.";
    case "DUPLICATE_SOURCE_IDENTITY":
      return `el identificador${shown} está repetido.`;
    case "CODE_DUPLICATE":
      return `el código${shown} aparece más de una vez; se importará sin código.`;
    case "CODE_INVALID":
      return "el código no es válido; se importará sin código.";
    case "FORMULA_NOT_ALLOWED":
      return "contiene una fórmula. Escribe el valor directamente.";
    case "CONTROL_LEVEL_INVALID":
      return `el nivel de control${shown} no se reconoce y se ignora.`;
    case "DECOMPOSITION_KIND_INVALID":
      return `el tipo de descomposición${shown} no se reconoce y se ignora.`;
    case "DICTIONARY_INVALID":
      return "el diccionario de la WBS no es válido y se ignora.";
    case "FIELD_TYPE_INVALID":
      return "un campo tiene un tipo de valor no válido.";
    case "CELL_TOO_LONG":
      return "una celda es demasiado larga.";
    case "EXTRA_CELLS_IGNORED":
      return "hay celdas más allá de la cabecera; se ignoran.";
    case "SCHEDULE_FIELD_IGNORED":
      return `la columna de cronograma${shown} no forma parte de la WBS y se ignora.`;
    case "COST_FIELD_IGNORED":
      return `la columna de coste${shown} no forma parte de la WBS y se ignora.`;
    case "UNKNOWN_COLUMN_IGNORED":
      return `la columna${shown} no se reconoce y se ignora.`;
    case "DUPLICATE_COLUMN":
      return `dos columnas significan lo mismo${shown}.`;
    case "AUTHORITY_FIELD_REJECTED":
      return `el campo${shown} no se puede importar: una fuente de WBS no aprueba ni fija identificadores.`;
    case "MISSING_NAME_COLUMN":
      return "falta la columna name con el nombre de cada elemento.";
    case "MISSING_HIERARCHY_COLUMNS":
      return "falta una columna de jerarquía: usa level, parent_code o parent_id.";
    case "NO_WBS_SHEET":
      return "ninguna hoja tiene a la vez la columna name y una columna de jerarquía.";
    case "SHEET_NOT_FOUND":
      return `la hoja${shown} no existe.`;
    case "EMPTY_IMPORT":
      return "el archivo no contiene filas de WBS.";
    case "CSV_ENCODING":
      return "el CSV debe estar codificado en UTF-8.";
    case "CSV_DELIMITER_AMBIGUOUS":
      return "no se puede saber el separador del CSV. Usa coma, punto y coma o tabulador.";
    case "CSV_HEADER_NOT_RECOGNIZED":
      return "no se reconoce la cabecera del CSV. Necesita la columna name.";
    case "CSV_INVALID":
      return "el CSV no es válido.";
    case "JSON_INVALID":
    case "JSON_SCHEMA":
    case "JSON_DUPLICATE_KEY":
    case "JSON_UNKNOWN_FIELD":
    case "JSON_TOO_DEEP":
      return "el JSON no cumple el formato wbs-import/v1.";
    case "XLSX_MACROS_NOT_SUPPORTED":
      return "los libros con macros no se importan. Guarda una copia .xlsx sin macros.";
    case "XLSX_UNREADABLE":
      return "no se puede leer el archivo .xlsx.";
    case "XLSX_TOO_LARGE":
    case "XLSX_TOO_MANY_SHEETS":
    case "TOO_MANY_COLUMNS":
    case "TOO_MANY_ROWS":
    case "FILE_TOO_LARGE":
      return "el archivo supera los límites de importación.";
    default:
      return item.severity === "WARNING"
        ? "aviso del lector del archivo."
        : "el archivo tiene un error que impide crear el borrador.";
  }
}

export function describeDiagnostic(item: ImportDiagnostic): string {
  const where = describeSourceRef(item.source_ref);
  const body = text(item);
  if (!where) return body.charAt(0).toUpperCase() + body.slice(1);
  return `${where}: ${body}`;
}

export const WBS_TEMPLATE_CSV =
  "code,name,level\n" +
  "1,Ingeniería,1\n" +
  "1.1,Ingeniería básica,2\n" +
  "1.2,Ingeniería de detalle,2\n" +
  "2,Suministros,1\n" +
  "2.1,Equipos principales,2\n" +
  "3,Construcción y montaje,1\n" +
  "3.1,Obra civil,2\n" +
  "3.2,Montaje mecánico,2\n" +
  "4,Puesta en marcha,1\n";
