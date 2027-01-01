//! Command line: `engine CONFIG.json [REPO_ROOT]` reads card scripts from REPO_ROOT/data/forge and prints
//! the result as JSON.

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.len() < 2 {
        eprintln!("usage: engine CONFIG.json [REPO_ROOT]");
        std::process::exit(2);
    }
    let cfg = std::fs::read_to_string(&args[1]).expect("read config");
    let root = args.get(2).cloned().unwrap_or_else(|| "..".to_string());
    drawseven_engine::data::set_root(&root);
    println!("{}", drawseven_engine::run_json(&cfg, "", ""));
}
