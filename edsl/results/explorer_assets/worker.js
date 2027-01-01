// Run SQL off the UI thread so even a recursive query can be cancelled.
let database;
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

self.onmessage = async ({ data }) => {
  try {
    if (data.wasm) {
      const SQL = await initSqlJs({ wasmBinary: data.wasm });
      database = new SQL.Database(data.bytes);
      database.run("PRAGMA query_only=ON");
      postMessage({ ready: true });
    } else {
      postMessage({ id: data.id, results: data.queries.map(query) });
    }
  } catch (error) {
    postMessage({ id: data.id, error: error.message || String(error) });
  }
};
