use std::io::{self, BufRead, Write};

fn main() -> io::Result<()> {
    let mut stdout = io::stdout().lock();
    let mut worker = edsl_machine::Worker::default();
    for line in io::stdin().lock().lines() {
        writeln!(stdout, "{}", worker.respond(line?.as_bytes()))?;
        stdout.flush()?;
    }
    Ok(())
}
