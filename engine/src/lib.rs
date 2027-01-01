//! draw-seven rules engine: a Rust port of goldfish/rules (Forge card scripts, GPL-3), for speed in the
//! browser (WebAssembly) and on the command line. The Python engine stays the reference; see tests.

pub mod actions;
pub mod ai;
pub mod combo;
pub mod core;
pub mod core2;
pub mod data;
pub mod effects;
pub mod keywords;
pub mod rng;
pub mod run;
pub mod turn;

use std::collections::HashMap;

/// Run games from a JSON config; scripts (normalised name -> Forge script) and tokens (script name -> text)
/// are added to the registry first. Returns the result as JSON.
pub fn run_json(config: &str, scripts: &str, tokens: &str) -> String {
    if !scripts.is_empty() {
        if let Ok(m) = serde_json::from_str::<HashMap<String, String>>(scripts) {
            for (k, v) in m {
                data::add_script(&k, &v);
            }
        }
    }
    if !tokens.is_empty() {
        data::add_tokens_json(tokens);
    }
    match serde_json::from_str::<run::Config>(config) {
        Ok(cfg) => run::run_games(&cfg).to_string(),
        Err(e) => serde_json::json!({"error": format!("bad config: {}", e)}).to_string(),
    }
}

/// WebAssembly exports (no bindings generator): the page copies UTF-8 strings in with ds_alloc, calls ds_run,
/// reads ds_out_len bytes at the returned pointer, and frees its inputs with ds_free. Import: env.js_now() -> seconds.
#[cfg(target_arch = "wasm32")]
mod wasm {
    use std::cell::RefCell;

    thread_local! {
        static OUT: RefCell<Vec<u8>> = const { RefCell::new(Vec::new()) };
    }

    #[no_mangle]
    pub extern "C" fn ds_alloc(n: usize) -> *mut u8 {
        let mut v: Vec<u8> = Vec::with_capacity(n.max(1));
        let p = v.as_mut_ptr();
        std::mem::forget(v);
        p
    }

    #[no_mangle]
    pub unsafe extern "C" fn ds_free(p: *mut u8, n: usize) {
        drop(Vec::from_raw_parts(p, 0, n.max(1)));
    }

    unsafe fn s<'a>(p: *const u8, n: usize) -> &'a str {
        std::str::from_utf8(std::slice::from_raw_parts(p, n)).unwrap_or("")
    }

    #[no_mangle]
    pub unsafe extern "C" fn ds_run(cp: *const u8, cl: usize, sp: *const u8, sl: usize, tp: *const u8, tl: usize) -> *const u8 {
        let out = super::run_json(s(cp, cl), s(sp, sl), s(tp, tl));
        OUT.with(|o| {
            *o.borrow_mut() = out.into_bytes();
            o.borrow().as_ptr()
        })
    }

    #[no_mangle]
    pub extern "C" fn ds_out_len() -> usize {
        OUT.with(|o| o.borrow().len())
    }
}
