// HTTP host for the generated edsl_machine library. No Python runtime or worker.
mod storage;

use axum::{
    body::Bytes,
    extract::{DefaultBodyLimit, Path, Request, State},
    http::{header, HeaderMap, StatusCode},
    middleware::{self, Next},
    response::{Html, IntoResponse, Response},
    routing::{get, post},
    Json, Router,
};
use serde_json::{json, Value as V};
use std::{env, sync::Arc};
use storage::Store;
use uuid::Uuid;

const OPENAPI: &str = include_str!("openapi.json");
const DOCS: &str = include_str!("docs.html");
type Result<T> = std::result::Result<T, Error>;

struct Error(StatusCode, String);
impl Error {
    fn invalid(message: impl Into<String>) -> Self {
        Self(StatusCode::UNPROCESSABLE_ENTITY, message.into())
    }
    fn missing() -> Self {
        Self(StatusCode::NOT_FOUND, "Unknown session".into())
    }
    fn storage() -> Self {
        Self(
            StatusCode::SERVICE_UNAVAILABLE,
            "Session storage unavailable".into(),
        )
    }
}
impl IntoResponse for Error {
    fn into_response(self) -> Response {
        (self.0, Json(json!({"error":self.1}))).into_response()
    }
}

#[derive(Clone)]
struct Operation {
    machine: String,
    kind: String,
    command: Option<String>,
}

impl Operation {
    fn writes(&self) -> bool {
        matches!(self.kind.as_str(), "execute" | "close_result")
    }

    fn apply(&self, document: &mut V, current: &V, inputs: V) -> Result<V> {
        let instance = &mut document[&self.machine];
        let closed = instance["closed"].as_bool().ok_or_else(Error::storage)?;
        let evaluate = |op: &str| {
            edsl_machine::run(&json!({
                "machine":self.machine, "op":op, "command":self.command,
                "state":instance["state"], "inputs":inputs, "current":current, "closed":closed
            }))
            .map_err(Error::invalid)
        };
        if self.kind == "complete" {
            return Ok(json!({"complete":evaluate("complete")?, "closed":closed}));
        }
        if !self.writes() {
            return evaluate("render_view");
        }
        if closed {
            return Err(Error(StatusCode::CONFLICT, "Machine already closed".into()));
        }
        if self.kind == "close_result" && evaluate("complete")? != true {
            return Err(Error(StatusCode::CONFLICT, "Machine is incomplete".into()));
        }
        let mut result = evaluate(&self.kind)?;
        let event = &result["event"];
        if event["status"] != "rejected" {
            if self.kind == "close_result" {
                instance["closed"] = V::Bool(true);
            }
            instance["state"] = result["state"].take();
        }
        let event = &result["event"];
        Ok(
            json!({"status":event["status"],"changed":event["changed"],"reason_code":event["reason_code"]}),
        )
    }
}

struct App {
    initial: V,
    store: Store,
    auth: String,
}

async fn authorize(State(app): State<Arc<App>>, req: Request, next: Next) -> Response {
    let mut response = if req
        .headers()
        .get(header::AUTHORIZATION)
        .is_some_and(|v| v == app.auth.as_str())
    {
        next.run(req).await
    } else {
        let mut r = Error(StatusCode::UNAUTHORIZED, "Bearer token required".into()).into_response();
        r.headers_mut()
            .insert(header::WWW_AUTHENTICATE, "Bearer".parse().unwrap());
        r
    };
    response
        .headers_mut()
        .insert(header::CACHE_CONTROL, "no-store".parse().unwrap());
    response
}

async fn create(State(app): State<Arc<App>>) -> Result<impl IntoResponse> {
    let id = Uuid::new_v4().to_string();
    app.store.create(&id, app.initial.clone()).await?;
    Ok((StatusCode::CREATED, Json(json!({"id":id}))))
}

async fn dispatch(
    app: Arc<App>,
    id: String,
    op: Operation,
    headers: HeaderMap,
    body: Bytes,
) -> Result<Json<V>> {
    let mut current = json!({});
    if let Some(value) = headers.get("x-edsl-current") {
        current = serde_json::from_slice(value.as_bytes())
            .ok()
            .filter(V::is_object)
            .ok_or_else(|| Error::invalid("X-EDSL-Current must be a JSON object"))?;
    }
    let inputs = if op.command.is_some() {
        let mime = headers
            .get(header::CONTENT_TYPE)
            .and_then(|h| h.to_str().ok())
            .unwrap_or("");
        if !mime
            .split(';')
            .next()
            .unwrap_or("")
            .trim()
            .eq_ignore_ascii_case("application/json")
        {
            return Err(Error(
                StatusCode::UNSUPPORTED_MEDIA_TYPE,
                "Expected application/json".into(),
            ));
        }
        serde_json::from_slice(&body)
            .ok()
            .filter(V::is_object)
            .ok_or_else(|| Error::invalid("Expected a JSON object of command inputs"))?
    } else {
        json!({})
    };
    app.store.apply(&id, &op, current, inputs).await.map(Json)
}

async fn serve(port: u16, auth: String) -> std::result::Result<(), String> {
    let spec: V = serde_json::from_str(OPENAPI).unwrap();
    let mut initial = json!({});
    let mut api = Router::new()
        .route(
            "/openapi.json",
            get(|| async { ([(header::CONTENT_TYPE, "application/json")], OPENAPI) }),
        )
        .route("/sessions", post(create));
    for (path, item) in spec["paths"].as_object().unwrap() {
        let (method, definition) = item.as_object().unwrap().iter().next().unwrap();
        let Some(machine) = definition["x-edsl-machine"].as_str() else {
            continue;
        };
        if initial.get(machine).is_none() {
            let state = edsl_machine::run(&json!({"machine":machine,"op":"initial_state"}))?;
            initial[machine] = json!({"state":state,"closed":false});
        }
        let op = Operation {
            machine: machine.to_owned(),
            kind: definition["x-edsl-operation"].as_str().unwrap().to_owned(),
            command: definition["x-edsl-command"].as_str().map(str::to_owned),
        };
        let handler =
            move |State(app): State<Arc<App>>,
                  Path(id): Path<String>,
                  headers: HeaderMap,
                  body: Bytes| { dispatch(app, id, op, headers, body) };
        api = api.route(
            path,
            if method == "get" {
                get(handler)
            } else {
                post(handler)
            },
        );
    }
    let store = Store::open(spec["info"]["version"].as_str().unwrap())
        .await
        .map_err(|err| err.1)?;
    let mode = if matches!(store, Store::Memory(_)) {
        "memory"
    } else {
        "postgres"
    };
    let app = Arc::new(App {
        initial,
        store,
        auth,
    });
    let router = api
        .layer(DefaultBodyLimit::max(1024 * 1024))
        .layer(middleware::from_fn_with_state(app.clone(), authorize))
        .route("/docs", get(|| async {
            ([(header::CONTENT_SECURITY_POLICY, "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")], Html(DOCS))
        }))
        .with_state(app);
    let listener = tokio::net::TcpListener::bind(("127.0.0.1", port))
        .await
        .map_err(|e| e.to_string())?;
    let url = format!(
        "http://{}",
        listener.local_addr().map_err(|e| e.to_string())?
    );
    println!(
        "{}",
        json!({"url":url,"docs":format!("{url}/docs"),"storage":mode})
    );
    axum::serve(listener, router)
        .await
        .map_err(|e| e.to_string())
}

#[tokio::main]
async fn main() -> std::result::Result<(), String> {
    let args: Vec<String> = env::args().skip(1).collect();
    let port = match args.as_slice() {
        [] => 8080,
        [flag, value] if flag == "--port" => value.parse().map_err(|_| "Invalid port")?,
        [flag] if flag == "--help" => {
            println!("Usage: server [--port PORT]\nListens on 127.0.0.1:8080 by default. Set EDSL_SERVER_TOKEN (16+ visible ASCII characters). Optional EDSL_SERVER_DATABASE_URL for local PostgreSQL. Open /docs to try the API.");
            return Ok(());
        }
        _ => return Err("Usage: server [--port PORT]".into()),
    };
    let token = env::var("EDSL_SERVER_TOKEN").unwrap_or_default();
    if token.len() < 16 || !token.bytes().all(|b| b.is_ascii_graphic()) {
        return Err("Set EDSL_SERVER_TOKEN to at least 16 visible ASCII characters".into());
    }
    serve(port, format!("Bearer {token}")).await
}
