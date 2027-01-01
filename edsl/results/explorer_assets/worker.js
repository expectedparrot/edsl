// The same read-only engine runs in a worker or, where workers are blocked,
// directly in the page. The script is embedded once and reused by the worker.
async function openResultsDatabase(bytes, wasm) {
  if (typeof WebAssembly === "undefined") throw Error("WebAssembly is unavailable.");
  const SQL = await initSqlJs({ wasmBinary: wasm });
  const database = new SQL.Database(bytes);
  database.run("PRAGMA query_only=ON");
  const trivia = /^(?:\s|--[^\n]*(?:\n|$)|\/\*[\s\S]*?\*\/)+/;
  function query({ sql, params = [], limit = 2000 }) {
    if (!/^(select|with)\b/i.test(sql.replace(trivia, "")) || sql.includes("\0")) {
      throw Error("Enter one SELECT or WITH query.");
    }
    for (const stmt of database.iterateStatements(sql)) {
      // SQLite parses the statement boundary, including quotes and comments.
      if (sql.slice(stmt.getSQL().length).replace(trivia, "")) {
        throw Error("Run one statement at a time.");
      }
      stmt.bind(params);
      const columns = stmt.getColumnNames();
      const rows = [];
      let size = 0;
      while (stmt.step()) {
        if (rows.length >= limit || size > 8000000) return { columns, rows, truncated: true };
        const values = stmt.get(null, { useBigInt: true });
        for (const v of values) size += v?.length ?? 8;
        rows.push(values);
      }
      return { columns, rows, truncated: false };
    }
    throw Error("Enter a query.");
  }

  return (queries) => queries.map(query);
}

if (typeof document === "undefined") {
  let execute;
  self.onmessage = async ({ data }) => {
    try {
      if (data.wasm) {
        execute = await openResultsDatabase(data.bytes, data.wasm);
        postMessage({ ready: true });
      } else {
        postMessage({ id: data.id, results: execute(data.queries) });
      }
    } catch (error) {
      postMessage({ id: data.id, error: error.message || String(error) });
    }
  };
}
