// Session documents use JSON text to preserve map order across restarts.
use super::{Error, Operation, Result, V};
use deadpool_postgres::{Manager, Pool};
use serde_json::json;
use std::{
    collections::HashMap,
    sync::{Arc, Mutex},
};
use tokio_postgres::NoTls;

pub enum Store {
    Memory(Mutex<HashMap<String, Arc<Mutex<V>>>>),
    Postgres { pool: Pool, version: String },
}

fn unavailable<T>(_: T) -> Error {
    Error::storage()
}

impl Store {
    pub async fn open(version: &str) -> Result<Self> {
        let url = match std::env::var("EDSL_SERVER_DATABASE_URL") {
            Err(std::env::VarError::NotPresent) => return Ok(Self::Memory(Mutex::default())),
            Ok(url) if !url.is_empty() => url,
            _ => return Err(Error::storage()),
        };
        let manager = Manager::new(url.parse().map_err(unavailable)?, NoTls);
        let pool = Pool::builder(manager)
            .max_size(16)
            .build()
            .map_err(unavailable)?;
        let client = pool.get().await.map_err(unavailable)?;
        client.batch_execute("
            CREATE TABLE IF NOT EXISTS edsl_server_sessions (
                id text PRIMARY KEY, definition text NOT NULL, document text NOT NULL
            );
            CREATE TABLE IF NOT EXISTS edsl_server_events (
                sequence bigserial PRIMARY KEY, session_id text NOT NULL REFERENCES edsl_server_sessions(id),
                recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(), event text NOT NULL
            );
            CREATE INDEX IF NOT EXISTS edsl_server_event_session ON edsl_server_events(session_id, sequence);
        ").await.map_err(unavailable)?;
        Ok(Self::Postgres {
            pool,
            version: version.to_owned(),
        })
    }

    pub async fn create(&self, id: &str, initial: V) -> Result<()> {
        match self {
            Self::Memory(sessions) => {
                sessions
                    .lock()
                    .map_err(unavailable)?
                    .insert(id.to_owned(), Arc::new(Mutex::new(initial)));
            }
            Self::Postgres { pool, version } => {
                let client = pool.get().await.map_err(unavailable)?;
                client.execute("INSERT INTO edsl_server_sessions (id,definition,document) VALUES ($1,$2,$3)",
                    &[&id, version, &initial.to_string()]).await.map_err(unavailable)?;
            }
        }
        Ok(())
    }

    pub async fn apply(&self, id: &str, op: &Operation, current: V, inputs: V) -> Result<V> {
        match self {
            Self::Memory(sessions) => {
                let session = sessions
                    .lock()
                    .map_err(unavailable)?
                    .get(id)
                    .cloned()
                    .ok_or_else(Error::missing)?;
                let mut document = session.lock().map_err(unavailable)?;
                op.apply(&mut document, &current, inputs)
            }
            Self::Postgres { pool, version } => {
                let mut client = pool.get().await.map_err(unavailable)?;
                let tx = client.transaction().await.map_err(unavailable)?;
                let row = tx.query_opt(
                    "SELECT document FROM edsl_server_sessions WHERE id=$1 AND definition=$2 FOR UPDATE",
                    &[&id, version]).await.map_err(unavailable)?.ok_or_else(Error::missing)?;
                let mut document: V = serde_json::from_str(row.get(0)).map_err(unavailable)?;
                let result = op.apply(&mut document, &current, inputs.clone())?;
                if op.writes() {
                    tx.execute(
                        "UPDATE edsl_server_sessions SET document=$2 WHERE id=$1",
                        &[&id, &document.to_string()],
                    )
                    .await
                    .map_err(unavailable)?;
                }
                let event = json!({"machine":op.machine, "operation":op.kind, "command":op.command,
                                   "current":current,"inputs":inputs,"result":result});
                tx.execute(
                    "INSERT INTO edsl_server_events (session_id,event) VALUES ($1,$2)",
                    &[&id, &event.to_string()],
                )
                .await
                .map_err(unavailable)?;
                tx.commit().await.map_err(unavailable)?;
                Ok(result)
            }
        }
    }
}
