// Parallel Multi-Core FM27 Season-Stats Binary Decoder, Compressed Columnar Store,
// and Zero-Dict SoA Analytics Engine (Table/Heatmap/Percentiles, Scatter, Player Modal, Compare Search).
// Follows KOLMOGOROV_OMEGA (contiguous SoA, narrow widths, flat byte arenas, ephemeral zero-idle cache)
// and HYPER_PARALLELIZATION_CORE (coarse-chunked std::thread::scope, zero locks in hot loops, GIL-free FFI).

use std::collections::{HashMap, HashSet};
use std::sync::Arc;

use crate::cm;
use crate::store::{
    FmStore, pack_delta_varint, pack_u16_transposed, unpack_delta_varint, unpack_u16_transposed,
    split_nul, DEV_NONE, SCORE_NONE,
};

pub const RAW_FIELD_COUNT: usize = 56;
pub const N_PUBLIC_STATS: usize = 85;
pub const N_METRICS: usize = 89; // 85 public STAT_DEFS + 4 Per-90 breakdown shares

// Attribute indices inside FmStore's 54-byte attr_vec matching dwrs.py ATTR_INDEX
pub(crate) const IDX_ACC: usize = 1;
pub(crate) const IDX_JMP: usize = 21;
pub(crate) const IDX_PACE: usize = 27;
pub(crate) const IDX_STA: usize = 32;

// Position bit indices 0..13 matching dwrs.py POSITION_TO_FMSAVE:
// 0:GK, 1:DC, 2:DL, 3:DR, 4:WBL, 5:WBR, 6:DM, 7:MC, 8:ML, 9:MR, 10:AMC, 11:AML, 12:AMR, 13:ST
const POS_PRIORITY: [u8; 14] = [13, 11, 12, 10, 7, 6, 9, 8, 5, 4, 3, 2, 1, 0];
const POS_TO_BUCKET: [u8; 14] = [
    0, // GK
    1, 1, 1, 1, 1, // DC, DL, DR, WBL, WBR -> DEF
    2, 2, 2, 2, 2, // DM, MC, ML, MR, AMC -> MID
    3, 3, 3, // AML, AMR, ST -> FWD
];

// Exact 1-to-1 match with logic/stats_engine.py STAT_DEFS[0..85].higher_is_better (+4 shares)
pub const HIGHER_IS_BETTER: [bool; N_METRICS] = [
    // General (0..11)
    true, true, true, true, true, true, false, false, false, true, false,
    // Attacking (11..27)
    true, true, true, true, true, true, true, true, true, true, true, true, true, true, true, true,
    // Passing (27..39)
    true, true, true, true, true, true, true, true, true, true, true, true,
    // Defending (39..57)
    true, true, true, true, true, true, true, true, true, true, true, true, true, true, true, true, false, false,
    // Goalkeeping (57..64)
    true, false, true, true, true, true, true,
    // Physical (64..66)
    true, true,
    // Derived (66..72)
    true, true, true, true, true, true,
    // Scouting (72..85): proj_ca, ca, pa, best_ip, best_oop, dev_pct, age(false), value, wage(false), pace, acc, sta, jmp
    true, true, true, true, true, true, false, true, false, true, true, true, true,
    // Internal shares (85..89)
    true, true, true, true,
];

#[inline]
pub fn primary_pos_from_mask(mask: u16, is_gk: bool) -> u8 {
    if is_gk || mask == 1 {
        return 0;
    }
    for &p in &POS_PRIORITY {
        if (mask & (1u16 << p)) != 0 {
            return p;
        }
    }
    7 // MC fallback
}

#[inline]
pub fn pos_bucket_from_primary(p: u8) -> u8 {
    POS_TO_BUCKET[(p as usize).min(13)]
}

#[inline]
pub fn fold_ascii_diacritic(src: &[u8], dst: &mut Vec<u8>) {
    if src.iter().all(|&b| b < 0x80) {
        dst.reserve(src.len());
        for &b in src {
            dst.push(b.to_ascii_lowercase());
        }
        return;
    }
    let s = String::from_utf8_lossy(src);
    dst.reserve(src.len());
    for ch in s.chars() {
        if ch.is_ascii() {
            dst.push((ch as u8).to_ascii_lowercase());
            continue;
        }
        match ch {
            'À' | 'Á' | 'Â' | 'Ã' | 'Ä' | 'Å' | 'à' | 'á' | 'â' | 'ã' | 'ä' | 'å'
            | 'Ā' | 'ā' | 'Ă' | 'ă' | 'Ą' | 'ą' => dst.push(b'a'),
            'Æ' | 'æ' => dst.extend_from_slice(b"ae"),
            'Ç' | 'ç' | 'Ć' | 'ć' | 'Ĉ' | 'ĉ' | 'Ċ' | 'ċ' | 'Č' | 'č' => dst.push(b'c'),
            'Ð' | 'ð' | 'Ď' | 'ď' | 'Đ' | 'đ' => dst.push(b'd'),
            'È' | 'É' | 'Ê' | 'Ë' | 'è' | 'é' | 'ê' | 'ë'
            | 'Ē' | 'ē' | 'Ĕ' | 'ĕ' | 'Ė' | 'ė' | 'Ę' | 'ę' | 'Ě' | 'ě' => dst.push(b'e'),
            'Ĝ' | 'ĝ' | 'Ğ' | 'ğ' | 'Ġ' | 'ġ' | 'Ģ' | 'ģ' => dst.push(b'g'),
            'Ĥ' | 'ĥ' | 'Ħ' | 'ħ' => dst.push(b'h'),
            'Ì' | 'Í' | 'Î' | 'Ï' | 'ì' | 'í' | 'î' | 'ï'
            | 'Ĩ' | 'ĩ' | 'Ī' | 'ī' | 'Ĭ' | 'ĭ' | 'Į' | 'į' | 'İ' | 'ı' => dst.push(b'i'),
            'Ĵ' | 'ĵ' => dst.push(b'j'),
            'Ķ' | 'ķ' | 'ĸ' => dst.push(b'k'),
            'Ĺ' | 'ĺ' | 'Ļ' | 'ļ' | 'Ľ' | 'ľ' | 'Ŀ' | 'ŀ' | 'Ł' | 'ł' => dst.push(b'l'),
            'Ñ' | 'ñ' | 'Ń' | 'ń' | 'Ņ' | 'ņ' | 'Ň' | 'ň' => dst.push(b'n'),
            'Ò' | 'Ó' | 'Ô' | 'Õ' | 'Ö' | 'Ø' | 'ò' | 'ó' | 'ô' | 'õ' | 'ö' | 'ø'
            | 'Ō' | 'ō' | 'Ŏ' | 'ŏ' | 'Ő' | 'ő' => dst.push(b'o'),
            'Œ' | 'œ' => dst.extend_from_slice(b"oe"),
            'Ŕ' | 'ŕ' | 'Ŗ' | 'ŗ' | 'Ř' | 'ř' => dst.push(b'r'),
            'Ś' | 'ś' | 'Ŝ' | 'ŝ' | 'Ş' | 'ş' | 'Š' | 'š' | 'Ș' | 'ș' => dst.push(b's'),
            'ß' | 'ẞ' => dst.extend_from_slice(b"ss"),
            '\u{0300}'..='\u{036F}' => {}
            'Ţ' | 'ţ' | 'Ť' | 'ť' | 'Ŧ' | 'ŧ' | 'Ț' | 'ț' => dst.push(b't'),
            'Ù' | 'Ú' | 'Û' | 'Ü' | 'ù' | 'ú' | 'û' | 'ü'
            | 'Ũ' | 'ũ' | 'Ū' | 'ū' | 'Ŭ' | 'ŭ' | 'Ů' | 'ů' | 'Ű' | 'ű' | 'Ų' | 'ų' => dst.push(b'u'),
            'Ŵ' | 'ŵ' => dst.push(b'w'),
            'Ý' | 'ý' | 'ÿ' | 'Ŷ' | 'ŷ' | 'Ÿ' => dst.push(b'y'),
            'Ź' | 'ź' | 'Ż' | 'ż' | 'Ž' | 'ž' => dst.push(b'z'),
            'Þ' | 'þ' => dst.extend_from_slice(b"th"),
            _ => {
                for lc in ch.to_lowercase() {
                    let mut tmp = [0u8; 4];
                    dst.extend_from_slice(lc.encode_utf8(&mut tmp).as_bytes());
                }
            }
        }
    }
}

#[inline]
fn contains_subslice(hay: &[u8], needle: &[u8]) -> bool {
    let nl = needle.len();
    if nl == 0 {
        return true;
    }
    if nl > hay.len() {
        return false;
    }
    let first = needle[0];
    let mut i = 0usize;
    let limit = hay.len() - nl;
    while i <= limit {
        if hay[i] == first && &hay[i..i + nl] == needle {
            return true;
        }
        i += 1;
    }
    false
}

// ---------------------------------------------------------------------------
// 1. Dynamic SeasonFullLayout parser + Compressed Columnar CompactStatsBlock
// ---------------------------------------------------------------------------

#[derive(Clone, Copy, Default)]
struct FieldSpec {
    off: u16,
    width: u8, // 0=absent, 1=u8, 2=u16, 4=u32
    flags: u8, // bit0=signed, bit1=outfield_only, bit2=gk_only
    unit: u16, // 1, 10, 100
}

struct SeasonFullLayout {
    section_schema: u16,
    line_bytes: usize,
    header_bytes: usize,
    block_bytes: usize,
    footer_bytes: usize,
    own_slots: usize,
    other_team_slots: usize,
    other_team_lead_bytes: usize,
    max_other_teams: usize,
    max_rating_items: usize,
    rating_item_bytes: usize,
    max_form_entries: usize,
    form_entry_bytes: usize,
    rating_scale: u16,
    require_unique: bool,
    line_marker: Vec<u8>,
    slot_kinds: Vec<u8>, // 0=other, 1=league, 2=cup, 3=continental, 4=intl, 5=overall, 6=cal_overall
    fields: [FieldSpec; RAW_FIELD_COUNT],
}

impl SeasonFullLayout {
    fn parse(blob: &[u8]) -> Result<Self, &'static str> {
        if blob.len() < 34 {
            return Err("layout too short");
        }
        let mut o = 0usize;
        let ru16 = |b: &[u8], p: &mut usize| -> u16 {
            let v = u16::from_le_bytes([b[*p], b[*p + 1]]);
            *p += 2;
            v
        };
        let section_schema = ru16(blob, &mut o);
        let line_bytes = ru16(blob, &mut o) as usize;
        let header_bytes = ru16(blob, &mut o) as usize;
        let block_bytes = ru16(blob, &mut o) as usize;
        let footer_bytes = ru16(blob, &mut o) as usize;
        let own_slots = ru16(blob, &mut o) as usize;
        let other_team_slots = ru16(blob, &mut o) as usize;
        let other_team_lead_bytes = ru16(blob, &mut o) as usize;
        let max_other_teams = ru16(blob, &mut o) as usize;
        let max_rating_items = ru16(blob, &mut o) as usize;
        let rating_item_bytes = ru16(blob, &mut o) as usize;
        let max_form_entries = ru16(blob, &mut o) as usize;
        let form_entry_bytes = ru16(blob, &mut o) as usize;
        let rating_scale = ru16(blob, &mut o).max(1);
        let require_unique = blob[o] != 0;
        o += 1;
        let mlen = blob[o] as usize;
        o += 1;
        if line_bytes == 0 || mlen == 0 || mlen > line_bytes {
            return Err("invalid layout line_bytes or marker len");
        }
        if o + mlen + 1 > blob.len() {
            return Err("layout truncated marker");
        }
        let line_marker = blob[o..o + mlen].to_vec();
        o += mlen;
        let n_slots = blob[o] as usize;
        o += 1;
        if o + n_slots + RAW_FIELD_COUNT * 6 > blob.len() {
            return Err("layout truncated fields");
        }
        let slot_kinds = blob[o..o + n_slots].to_vec();
        o += n_slots;
        let mut fields = [FieldSpec::default(); RAW_FIELD_COUNT];
        for f in &mut fields {
            let off = ru16(blob, &mut o);
            let width = blob[o];
            let flags = blob[o + 1];
            o += 2;
            let unit = ru16(blob, &mut o).max(1);
            if !matches!(width, 0 | 1 | 2 | 4) {
                return Err("invalid field width");
            }
            if width > 0 && (off as usize) + (width as usize) > line_bytes {
                return Err("field offset out of line bounds");
            }
            *f = FieldSpec { off, width, flags, unit };
        }
        Ok(Self {
            section_schema,
            line_bytes,
            header_bytes,
            block_bytes,
            footer_bytes,
            own_slots,
            other_team_slots,
            other_team_lead_bytes,
            max_other_teams,
            max_rating_items,
            rating_item_bytes,
            max_form_entries,
            form_entry_bytes,
            rating_scale,
            require_unique,
            line_marker,
            slot_kinds,
            fields,
        })
    }
}

/// Ultra-compact rANS-compressed full season stats block (~85-120 KB for ~6,200 active players!).
/// Kept resident inside FmStore and serialized in FMCS09 wire format.
#[derive(Clone)]
pub struct CompactStatsBlock {
    pub active_count: usize,
    pub rating_scale: u16,
    pub row_idxs_comp: Vec<u8>,       // delta-varint + cm::compress_optimal of sorted u32 row indices
    pub field_cols: Vec<Vec<u8>>,     // RAW_FIELD_COUNT compressed columns (tag: 0=zeros, 1=u8, 2=u16_tr)
}

impl CompactStatsBlock {
    pub fn memory_bytes(&self) -> u64 {
        let mut tot = self.row_idxs_comp.len() as u64;
        for c in &self.field_cols {
            tot += c.len() as u64;
        }
        tot
    }

    pub fn to_bytes(&self) -> Vec<u8> {
        let mut out = Vec::with_capacity(self.memory_bytes() as usize + 512);
        out.extend_from_slice(&(self.active_count as u32).to_le_bytes());
        out.extend_from_slice(&self.rating_scale.to_le_bytes());
        out.extend_from_slice(&(self.row_idxs_comp.len() as u32).to_le_bytes());
        out.extend_from_slice(&self.row_idxs_comp);
        out.push(self.field_cols.len() as u8);
        for c in &self.field_cols {
            out.extend_from_slice(&(c.len() as u32).to_le_bytes());
            out.extend_from_slice(c);
        }
        out
    }

    pub fn from_bytes(buf: &[u8]) -> Result<Self, &'static str> {
        if buf.len() < 11 {
            return Err("stats block too short");
        }
        let mut o = 0usize;
        let active_count = u32::from_le_bytes(buf[o..o + 4].try_into().unwrap()) as usize;
        o += 4;
        let rating_scale = u16::from_le_bytes(buf[o..o + 2].try_into().unwrap()).max(1);
        o += 2;
        let rl = u32::from_le_bytes(buf[o..o + 4].try_into().unwrap()) as usize;
        o += 4;
        if o + rl + 1 > buf.len() {
            return Err("stats block truncated row_idxs");
        }
        let row_idxs_comp = buf[o..o + rl].to_vec();
        o += rl;
        let nf = buf[o] as usize;
        o += 1;
        if nf != RAW_FIELD_COUNT {
            return Err("stats block invalid field count");
        }
        let mut field_cols = Vec::with_capacity(nf);
        for _ in 0..nf {
            if o + 4 > buf.len() {
                return Err("stats block truncated col len");
            }
            let cl = u32::from_le_bytes(buf[o..o + 4].try_into().unwrap()) as usize;
            o += 4;
            if o + cl > buf.len() {
                return Err("stats block truncated col");
            }
            field_cols.push(buf[o..o + cl].to_vec());
            o += cl;
        }
        Ok(Self { active_count, rating_scale, row_idxs_comp, field_cols })
    }

    pub fn dec_row_idxs(&self) -> Vec<u32> {
        if self.active_count == 0 {
            return Vec::new();
        }
        let raw = cm::decompress_optimal(&self.row_idxs_comp);
        unpack_delta_varint(&raw, self.active_count)
            .into_iter()
            .map(|v| v as u32)
            .collect()
    }

    pub fn dec_all_fields_parallel(&self) -> Vec<Vec<u16>> {
        let m = self.active_count;
        let nf = self.field_cols.len();
        if m == 0 || nf == 0 {
            return vec![Vec::new(); RAW_FIELD_COUNT];
        }
        let n_threads = std::thread::available_parallelism().map(|p| p.get()).unwrap_or(4).min(8);
        let cols_ref = &self.field_cols;
        let mut out: Vec<Vec<u16>> = vec![Vec::new(); RAW_FIELD_COUNT];
        let mut parts: Vec<Vec<(usize, Vec<u16>)>> = Vec::with_capacity(n_threads);
        std::thread::scope(|s| {
            let mut hs = Vec::with_capacity(n_threads);
            for wid in 0..n_threads {
                hs.push(s.spawn(move || {
                    let mut local = Vec::new();
                    let mut fi = wid;
                    while fi < nf {
                        let blob = &cols_ref[fi];
                        let mut dec: Vec<u16> = if blob.is_empty() || blob[0] == 0 {
                            vec![0u16; m]
                        } else if blob[0] == 1 {
                            let raw = cm::decompress_optimal(&blob[1..]);
                            raw.into_iter().map(|b| b as u16).collect()
                        } else {
                            let raw = cm::decompress_optimal(&blob[1..]);
                            if raw.len() >= m.saturating_mul(2) {
                                unpack_u16_transposed(&raw, m)
                            } else {
                                let mut padded = raw;
                                padded.resize(m.saturating_mul(2), 0);
                                unpack_u16_transposed(&padded, m)
                            }
                        };
                        dec.resize(m, 0);
                        local.push((fi, dec));
                        fi += n_threads;
                    }
                    local
                }));
            }
            for h in hs {
                parts.push(h.join().unwrap());
            }
        });
        for chunk in parts {
            for (fi, v) in chunk {
                if fi < RAW_FIELD_COUNT {
                    out[fi] = v;
                }
            }
        }
        for col in &mut out {
            if col.len() != m {
                col.resize(m, 0);
            }
        }
        out
    }

    /// Compress 56 parallel u16 columns + sorted row_idxs in parallel across CPU cores!
    pub fn build_compressed(row_idxs: &[u32], raw_cols: &[Vec<u16>], rating_scale: u16) -> Self {
        let m = row_idxs.len();
        if m == 0 {
            return Self {
                active_count: 0,
                rating_scale: rating_scale.max(1),
                row_idxs_comp: Vec::new(),
                field_cols: vec![vec![0u8]; RAW_FIELD_COUNT],
            };
        }
        let n_threads = std::thread::available_parallelism().map(|p| p.get()).unwrap_or(4).min(8);
        let mut row_idxs_comp = Vec::new();
        let mut field_cols = vec![Vec::new(); RAW_FIELD_COUNT];
        std::thread::scope(|s| {
            let h_ri = s.spawn(|| {
                let r64: Vec<i64> = row_idxs.iter().map(|&x| x as i64).collect();
                cm::compress_optimal(&pack_delta_varint(&r64))
            });
            let mut hs = Vec::with_capacity(n_threads);
            for wid in 0..n_threads {
                hs.push(s.spawn(move || {
                    let mut local = Vec::new();
                    let mut fi = wid;
                    while fi < RAW_FIELD_COUNT {
                        let col = &raw_cols[fi];
                        let mut mx = 0u16;
                        for &v in col {
                            if v > mx {
                                mx = v;
                            }
                        }
                        let blob = if mx == 0 {
                            vec![0u8]
                        } else if mx <= 255 && fi != 49 {
                            let b8: Vec<u8> = col.iter().map(|&v| v as u8).collect();
                            let c = cm::compress_optimal(&b8);
                            let mut v = Vec::with_capacity(1 + c.len());
                            v.push(1);
                            v.extend_from_slice(&c);
                            v
                        } else {
                            let c = cm::compress_optimal(&pack_u16_transposed(col));
                            let mut v = Vec::with_capacity(1 + c.len());
                            v.push(2);
                            v.extend_from_slice(&c);
                            v
                        };
                        local.push((fi, blob));
                        fi += n_threads;
                    }
                    local
                }));
            }
            row_idxs_comp = h_ri.join().unwrap();
            for h in hs {
                for (fi, blob) in h.join().unwrap() {
                    field_cols[fi] = blob;
                }
            }
        });
        Self {
            active_count: m,
            rating_scale: rating_scale.max(1),
            row_idxs_comp,
            field_cols,
        }
    }
}

#[inline]
fn read_field_raw(body: &[u8], line_off: usize, fs: FieldSpec, is_gk: bool) -> i64 {
    if fs.width == 0 {
        return 0;
    }
    if (fs.flags & 2) != 0 && is_gk {
        return 0; // outfield_only
    }
    if (fs.flags & 4) != 0 && !is_gk {
        return 0; // gk_only
    }
    let p = line_off + fs.off as usize;
    if p + (fs.width as usize) > body.len() {
        return 0;
    }
    match fs.width {
        1 => {
            if (fs.flags & 1) != 0 { body[p] as i8 as i64 } else { body[p] as i64 }
        }
        2 => {
            let u = u16::from_le_bytes([body[p], body[p + 1]]);
            if (fs.flags & 1) != 0 { u as i16 as i64 } else { u as i64 }
        }
        4 => {
            let u = u32::from_le_bytes([body[p], body[p + 1], body[p + 2], body[p + 3]]);
            if (fs.flags & 1) != 0 { u as i32 as i64 } else { u as i64 }
        }
        _ => 0,
    }
}

/// Zero-copy sequential skeleton walk + Multi-core parallel decode + rANS compress directly from raw FM27 SPAN_REGION frame!
pub fn decode_frame_into_stats_block(
    store: &FmStore,
    body: &[u8],
    layout_blob: &[u8],
    pindex_keys: &[u32],
    uid_vals: &[i64],
) -> Result<CompactStatsBlock, &'static str> {
    let lay = SeasonFullLayout::parse(layout_blob)?;
    let mut expected_hdr = [0u8; 8];
    expected_hdr[..6].copy_from_slice(b"\x03\x01tad.");
    expected_hdr[6..8].copy_from_slice(&lay.section_schema.to_le_bytes());
    if body.len() < 8 || &body[..8] != &expected_hdr {
        return Err("bad season stats magic");
    }

    // Build pindex -> store row_idx map via save_uid (uids[i] + diffs[i]), matching fmsave PlayerRecords.uids!
    let uids = store.dec_uids();
    let diffs = store.dec_save_uid_diffs();
    let p0 = store.dec_pos_col(0); // GK familiarity (FM natural GK threshold is >= 18)
    let mut suid_to_row: HashMap<i64, u32> = HashMap::with_capacity(store.count);
    for i in 0..store.count.min(uids.len()).min(diffs.len()) {
        suid_to_row.insert(uids[i].wrapping_add(diffs[i]), i as u32);
    }
    let mut pidx_to_row: HashMap<u32, (u32, bool)> = HashMap::with_capacity(pindex_keys.len().min(store.count));
    for (&pi, &suid) in pindex_keys.iter().zip(uid_vals.iter()) {
        if let Some(&ridx) = suid_to_row.get(&suid) {
            let is_gk = p0.get(ridx as usize).copied().unwrap_or(0) >= 18;
            pidx_to_row.insert(pi, (ridx, is_gk));
        }
    }

    // Phase A: Single-pass zero-alloc skeleton walk collecting ONLY active players' line offsets
    struct WalkItem {
        row_idx: u32,
        is_gk: bool,
        overall_offs: [u32; 17],
        n_overall: u8,
        comp_offs: [u32; 48],
        n_comp: u8,
        cal_offs: [u32; 4],
        n_cal: u8,
    }
    let end = body.len();
    let mlen = lay.line_marker.len();
    let line_bytes = lay.line_bytes;
    let mut pos = 8usize;
    let mut seen_keys: HashSet<u32> = if lay.require_unique { HashSet::with_capacity(16384) } else { HashSet::new() };
    let mut items: Vec<WalkItem> = Vec::with_capacity(8192);
    let mut seen_rows: HashSet<u32> = HashSet::with_capacity(8192);

    while pos < end {
        let marker = body[pos];
        if marker == 0 {
            break;
        }
        if marker != 1 || pos + 5 + lay.header_bytes > end {
            return Err("invalid record start");
        }
        let key = u32::from_le_bytes(body[pos + 1..pos + 5].try_into().unwrap());
        if lay.require_unique && !seen_keys.insert(key) {
            return Err("duplicate key");
        }
        pos += 5 + lay.header_bytes;

        let target = if key > 0 { pidx_to_row.get(&(key - 1)).copied() } else { None };
        let mut wi = WalkItem {
            row_idx: target.map(|t| t.0).unwrap_or(u32::MAX),
            is_gk: target.map(|t| t.1).unwrap_or(false),
            overall_offs: [0; 17],
            n_overall: 0,
            comp_offs: [0; 48],
            n_comp: 0,
            cal_offs: [0; 4],
            n_cal: 0,
        };

        // Own slots
        for slot_i in 0..lay.own_slots {
            if pos >= end {
                return Err("own slots eof");
            }
            if body[pos] == 0 {
                pos += 1;
            } else if pos + line_bytes <= end && &body[pos..pos + mlen] == lay.line_marker.as_slice() {
                if target.is_some() {
                    let sk = *lay.slot_kinds.get(slot_i).unwrap_or(&0);
                    if sk == 5 && (wi.n_overall as usize) < wi.overall_offs.len() {
                        wi.overall_offs[wi.n_overall as usize] = pos as u32;
                        wi.n_overall += 1;
                    } else if (sk == 1 || sk == 2 || sk == 3) && (wi.n_comp as usize) < wi.comp_offs.len() {
                        wi.comp_offs[wi.n_comp as usize] = pos as u32;
                        wi.n_comp += 1;
                    } else if sk == 6 && (wi.n_cal as usize) < wi.cal_offs.len() {
                        wi.cal_offs[wi.n_cal as usize] = pos as u32;
                        wi.n_cal += 1;
                    }
                }
                pos += line_bytes;
            } else {
                return Err("bad own slot");
            }
        }
        pos += lay.block_bytes;
        if pos + 4 > end {
            return Err("other_count eof");
        }
        let other_cnt = u32::from_le_bytes(body[pos..pos + 4].try_into().unwrap()) as usize;
        if other_cnt > lay.max_other_teams {
            return Err("other_cnt overflow");
        }
        pos += 4;
        for _ in 0..other_cnt {
            pos += lay.other_team_lead_bytes + 4;
            if pos > end {
                return Err("other team eof");
            }
            for slot_i in 0..lay.other_team_slots {
                if pos >= end {
                    return Err("other slots eof");
                }
                if body[pos] == 0 {
                    pos += 1;
                } else if pos + line_bytes <= end && &body[pos..pos + mlen] == lay.line_marker.as_slice() {
                    if target.is_some() {
                        let sk = *lay.slot_kinds.get(slot_i).unwrap_or(&0);
                        if sk == 5 && (wi.n_overall as usize) < wi.overall_offs.len() {
                            wi.overall_offs[wi.n_overall as usize] = pos as u32;
                            wi.n_overall += 1;
                        } else if (sk == 1 || sk == 2 || sk == 3) && (wi.n_comp as usize) < wi.comp_offs.len() {
                            wi.comp_offs[wi.n_comp as usize] = pos as u32;
                            wi.n_comp += 1;
                        } else if sk == 6 && (wi.n_cal as usize) < wi.cal_offs.len() {
                            wi.cal_offs[wi.n_cal as usize] = pos as u32;
                            wi.n_cal += 1;
                        }
                    }
                    pos += line_bytes;
                } else {
                    return Err("bad other slot");
                }
            }
        }
        if pos + 4 > end {
            return Err("rating_count eof");
        }
        let rat_cnt = u32::from_le_bytes(body[pos..pos + 4].try_into().unwrap()) as usize;
        if rat_cnt > lay.max_rating_items {
            return Err("rat_cnt overflow");
        }
        pos = pos
            .checked_add(4)
            .and_then(|p| rat_cnt.checked_mul(lay.rating_item_bytes).and_then(|s| p.checked_add(s)))
            .ok_or("rating pos overflow")?;
        if pos >= end {
            return Err("form eof");
        }
        let form_cnt = body[pos] as usize;
        if form_cnt > lay.max_form_entries {
            return Err("form_cnt overflow");
        }
        pos = pos
            .checked_add(1)
            .and_then(|p| form_cnt.checked_mul(lay.form_entry_bytes).and_then(|s| p.checked_add(s)))
            .ok_or("form pos overflow")?;
        if pos > end {
            return Err("form body eof");
        }

        if wi.row_idx != u32::MAX && (wi.n_overall > 0 || wi.n_comp > 0 || wi.n_cal > 0) {
            if seen_rows.insert(wi.row_idx) {
                items.push(wi);
            }
        }
    }
    if pos + 1 + lay.footer_bytes != end {
        return Err("footer length mismatch");
    }

    // Sort items ascending by row_idx so delta-varint row_idxs_comp is strictly monotonic!
    items.sort_unstable_by_key(|it| it.row_idx);

    // Phase B: Multi-core parallel field decode across disjoint chunks
    let n_items = items.len();
    let n_threads = std::thread::available_parallelism().map(|p| p.get()).unwrap_or(4).min(8);
    let chunk_sz = (n_items + n_threads - 1) / n_threads.max(1);
    let items_ref = &items;
    let lay_ref = &lay;

    let mut chunk_results: Vec<(Vec<u32>, Vec<[u16; RAW_FIELD_COUNT]>)> = Vec::with_capacity(n_threads);
    std::thread::scope(|s| {
        let mut hs = Vec::new();
        let mut start = 0usize;
        while start < n_items {
            let stop = (start + chunk_sz).min(n_items);
            hs.push(s.spawn(move || {
                let mut local_ridxs = Vec::with_capacity(stop - start);
                let mut local_rows: Vec<[u16; RAW_FIELD_COUNT]> = Vec::with_capacity(stop - start);
                let sum_lines = |offs: &[u32], is_gk: bool| -> ([i64; RAW_FIELD_COUNT], bool) {
                    let mut acc = [0i64; RAW_FIELD_COUNT];
                    let mut any = false;
                    for &lo in offs {
                        let o = lo as usize;
                        let mins = read_field_raw(body, o, lay_ref.fields[0], is_gk);
                        let st = read_field_raw(body, o, lay_ref.fields[1], is_gk);
                        let sub = read_field_raw(body, o, lay_ref.fields[2], is_gk);
                        if mins <= 0 && (st + sub) <= 0 {
                            continue;
                        }
                        any = true;
                        for f in 0..RAW_FIELD_COUNT {
                            acc[f] = acc[f].saturating_add(read_field_raw(body, o, lay_ref.fields[f], is_gk));
                        }
                    }
                    (acc, any)
                };
                for wi in &items_ref[start..stop] {
                    let (mut chosen, ok) = {
                        let mut res = ([0i64; RAW_FIELD_COUNT], false);
                        if wi.n_overall > 0 {
                            let (a, ok_o) = sum_lines(&wi.overall_offs[..wi.n_overall as usize], wi.is_gk);
                            res = (a, ok_o);
                        }
                        if (!res.1 || res.0[0] <= 0) && wi.n_comp > 0 {
                            let (c, ok_c) = sum_lines(&wi.comp_offs[..wi.n_comp as usize], wi.is_gk);
                            if ok_c && (c[0] > 0 || !res.1) {
                                res = (c, true);
                            }
                        }
                        if (!res.1 || res.0[0] <= 0) && wi.n_cal > 0 {
                            let (cl, ok_cl) = sum_lines(&wi.cal_offs[..wi.n_cal as usize], wi.is_gk);
                            if ok_cl && (cl[0] > 0 || !res.1) {
                                res = (cl, true);
                            }
                        }
                        res
                    };
                    if !ok || (chosen[0] <= 0 && (chosen[1] + chosen[2]) <= 0) {
                        continue;
                    }
                    // Normalize scaled fields if unit != canonical (100 for xg/npxg/xa/xgp, 10 for dist)
                    let scale_fix = |val: i64, unit: u16, target_unit: i64| -> i64 {
                        let u = unit as i64;
                        if u == target_unit || u <= 0 {
                            val
                        } else {
                            let num = val.saturating_mul(target_unit);
                            if num >= 0 { (num + u / 2) / u } else { (num - u / 2) / u }
                        }
                    };
                    chosen[13] = scale_fix(chosen[13], lay_ref.fields[13].unit, 100);
                    if lay_ref.fields[14].width > 0 {
                        chosen[14] = scale_fix(chosen[14], lay_ref.fields[14].unit, 100);
                    } else {
                        chosen[14] = chosen[13]; // npxg fallback = already-scaled xg
                    }
                    chosen[15] = scale_fix(chosen[15], lay_ref.fields[15].unit, 100);
                    chosen[49] = scale_fix(chosen[49], lay_ref.fields[49].unit, 100);
                    chosen[54] = scale_fix(chosen[54], lay_ref.fields[54].unit, 10);

                    let mut packed = [0u16; RAW_FIELD_COUNT];
                    for f in 0..RAW_FIELD_COUNT {
                        if f == 49 {
                            packed[f] = chosen[f].clamp(i16::MIN as i64, i16::MAX as i64) as i16 as u16;
                        } else {
                            packed[f] = chosen[f].clamp(0, u16::MAX as i64) as u16;
                        }
                    }
                    local_ridxs.push(wi.row_idx);
                    local_rows.push(packed);
                }
                (local_ridxs, local_rows)
            }));
            start = stop;
        }
        for h in hs {
            chunk_results.push(h.join().unwrap());
        }
    });

    let total_active: usize = chunk_results.iter().map(|c| c.0.len()).sum();
    let mut row_idxs = Vec::with_capacity(total_active);
    let mut cols: Vec<Vec<u16>> = (0..RAW_FIELD_COUNT).map(|_| Vec::with_capacity(total_active)).collect();
    for (ridxs, rows) in chunk_results {
        row_idxs.extend_from_slice(&ridxs);
        for row in rows {
            for f in 0..RAW_FIELD_COUNT {
                cols[f].push(row[f]);
            }
        }
    }

    Ok(CompactStatsBlock::build_compressed(&row_idxs, &cols, lay.rating_scale))
}

/// Build compressed CompactStatsBlock from pre-extracted (save_uid, [u16; 56]) rows (Python parser fallback).
pub fn build_stats_block_from_raw(
    store: &FmStore,
    uids_in: &[i64],
    fields_in: &[u16], // length = uids_in.len() * RAW_FIELD_COUNT
    rating_scale: u16,
) -> CompactStatsBlock {
    let m_in = uids_in.len();
    if m_in == 0 || fields_in.len() < m_in.saturating_mul(RAW_FIELD_COUNT) {
        return CompactStatsBlock::build_compressed(&[], &vec![Vec::new(); RAW_FIELD_COUNT], rating_scale);
    }
    let store_uids = store.dec_uids();
    let store_diffs = store.dec_save_uid_diffs();
    let mut suid_to_row: HashMap<i64, u32> = HashMap::with_capacity(store.count);
    for i in 0..store.count.min(store_uids.len()).min(store_diffs.len()) {
        suid_to_row.insert(store_uids[i].wrapping_add(store_diffs[i]), i as u32);
    }
    let mut pairs: Vec<(u32, usize)> = Vec::with_capacity(m_in);
    for (j, &u) in uids_in.iter().enumerate() {
        if let Some(&ridx) = suid_to_row.get(&u) {
            pairs.push((ridx, j));
        }
    }
    pairs.sort_unstable_by_key(|&(ridx, j)| (ridx, j));
    pairs.dedup_by_key(|p| p.0);
    let m = pairs.len();
    let mut row_idxs = Vec::with_capacity(m);
    let mut cols: Vec<Vec<u16>> = (0..RAW_FIELD_COUNT).map(|_| Vec::with_capacity(m)).collect();
    for (ridx, j) in pairs {
        row_idxs.push(ridx);
        let base = j * RAW_FIELD_COUNT;
        for f in 0..RAW_FIELD_COUNT {
            cols[f].push(fields_in[base + f]);
        }
    }
    CompactStatsBlock::build_compressed(&row_idxs, &cols, rating_scale)
}

// ---------------------------------------------------------------------------
// 2. Ephemeral Flat SoA Cache (built ONLY while Statistics/Modal is open,
//    explicitly dropped to 0 bytes on tab switch / idle trim!)
// ---------------------------------------------------------------------------

pub struct StatsSoaCache {
    pub m: usize,
    pub has_match_stats: bool,
    pub total_with_mins: usize,
    pub row_idxs: Vec<u32>,
    pub uids: Vec<u32>,
    pub uid_to_pos: HashMap<u32, u32>,
    pub ages: Vec<u8>,
    pub pos_masks: Vec<u16>,
    pub primary_pos: Vec<u8>,
    pub pos_bucket: Vec<u8>,
    pub is_gk: Vec<u8>,
    pub has_ms: Vec<u8>,
    // Flat contiguous byte arenas (ZERO per-player String allocations!)
    pub names_arena: Vec<u8>,
    pub name_offs: Vec<u32>,
    pub clubs_arena: Vec<u8>,
    pub club_offs: Vec<u32>,
    pub folded_arena: Vec<u8>, // "name\0club" diacritic-folded lowercase
    pub folded_offs: Vec<u32>,
    // 89 contiguous f32 metric columns (NaN = None/missing)
    pub metrics: Vec<Vec<f32>>,
}

#[inline]
fn f_p90(v: f32, mins: f32) -> f32 {
    if mins > 0.0 { v * 90.0 / mins } else { 0.0 }
}

#[inline]
fn f_pct(num: f32, den: f32) -> f32 {
    if den > 0.0 { num * 100.0 / den } else { 0.0 }
}

#[inline]
fn r2(v: f32) -> f32 {
    (v * 100.0).round() * 0.01
}

#[inline]
fn r1(v: f32) -> f32 {
    (v * 10.0).round() * 0.1
}

fn fill_row_metrics(
    out: &mut [f32; N_METRICS],
    raw: Option<&[u16; RAW_FIELD_COUNT]>,
    is_gk: bool,
    rating_scale: f32,
    fallback_apps: u16,
    fallback_goals: u16,
    fallback_assists: u16,
    fallback_avgr: Option<f32>,
    scouting: (f32, f32, f32, f32, f32, f32, f32, f32, f32, f32, f32, f32, f32),
) {
    for x in out.iter_mut() {
        *x = f32::NAN;
    }
    if let Some(r) = raw {
        let mins = r[0] as f32;
        let starts = r[1] as f32;
        let subs = r[2] as f32;
        let apps = starts + subs;
        let rated = r[3] as f32;
        let rsum = r[4] as f32;
        let avg_r = if rated > 0.0 {
            let v = rsum / (rated * rating_scale);
            if v > 0.0 && v <= 10.0 { r2(v) } else { f32::NAN }
        } else {
            f32::NAN
        };
        let gls = r[11] as f32;
        let ast = r[12] as f32;
        let xg = r[13] as f32 * 0.01;
        let npxg = r[14] as f32 * 0.01;
        let xa = r[15] as f32 * 0.01;
        let sh = r[16] as f32;
        let sot = r[17] as f32;
        let sh_ob = r[18] as f32;
        let ccc = r[19] as f32;
        let drb = r[20] as f32;
        let pa = r[23] as f32;
        let pc = r[24] as f32;
        let prgp = r[25] as f32;
        let kp = r[26] as f32;
        let opkp = r[27] as f32;
        let cra = r[28] as f32;
        let crc = r[29] as f32;
        let opca = r[30] as f32;
        let opcc = r[31] as f32;
        let tkla = r[32] as f32;
        let tklc = r[33] as f32;
        let ktkl = r[34] as f32;
        let inter = r[35] as f32;
        let prsa = r[36] as f32;
        let prsc = r[37] as f32;
        let blks = r[38] as f32;
        let shb = r[39] as f32;
        let clr = r[40] as f32;
        let hdra = r[41] as f32;
        let hdrw = r[42] as f32;
        let khdr = r[43] as f32;
        let posw = r[44] as f32;
        let posl = r[45] as f32;
        let ga = r[48] as f32;
        let xgp = (r[49] as i16) as f32 * 0.01;
        let svh = r[50] as f32;
        let svp = r[51] as f32;
        let svt = r[52] as f32;
        let sotf = r[53] as f32;
        let tot_sv = svh + svp + svt;
        let sv_pct = if sotf > 0.0 {
            r1(f_pct(tot_sv, sotf))
        } else if tot_sv + ga > 0.0 {
            r1(f_pct(tot_sv, tot_sv + ga))
        } else {
            0.0
        };
        let dist = r[54] as f32 * 0.1;
        let spr = r[55] as f32;

        // General 0..11
        out[0] = mins;
        out[1] = apps;
        out[2] = starts;
        out[3] = subs;
        out[4] = avg_r;
        out[5] = r[5] as f32;
        out[6] = r[6] as f32;
        out[7] = r[7] as f32;
        out[8] = r[8] as f32;
        out[9] = r[9] as f32;
        out[10] = r[10] as f32;
        // Attacking 11..27
        out[11] = gls;
        out[12] = r2(f_p90(gls, mins));
        out[13] = r2(xg);
        out[14] = r2(f_p90(xg, mins));
        out[15] = r2(f_p90(npxg, mins));
        out[16] = if sh > 0.0 { r2(xg / sh) } else { 0.0 };
        out[17] = r2(f_p90(sh, mins));
        out[18] = r2(f_p90(sot, mins));
        out[19] = r1(f_pct(sot, sh));
        out[20] = r1(f_pct(gls, sh));
        out[21] = r2(f_p90(sh_ob, mins));
        out[22] = ast;
        out[23] = r2(f_p90(ast, mins));
        out[24] = r2(f_p90(xa, mins));
        out[25] = r2(f_p90(ccc, mins));
        out[26] = r2(f_p90(drb, mins));
        // Passing 27..39
        out[27] = r2(f_p90(pa, mins));
        out[28] = r2(f_p90(pc, mins));
        out[29] = r1(f_pct(pc, pa));
        out[30] = r2(f_p90(prgp, mins));
        out[31] = r2(f_p90(kp, mins));
        out[32] = r2(f_p90(opkp, mins));
        out[33] = r2(f_p90(cra, mins));
        out[34] = r2(f_p90(crc, mins));
        out[35] = r1(f_pct(crc, cra));
        out[36] = r2(f_p90(opca, mins));
        out[37] = r2(f_p90(opcc, mins));
        out[38] = r1(f_pct(opcc, opca));
        // Defending 39..57
        out[39] = r2(f_p90(tkla, mins));
        out[40] = r2(f_p90(tklc, mins));
        out[41] = r1(f_pct(tklc, tkla));
        out[42] = r2(f_p90(ktkl, mins));
        out[43] = r2(f_p90(inter, mins));
        out[44] = r2(f_p90(prsa, mins));
        out[45] = r2(f_p90(prsc, mins));
        out[46] = r1(f_pct(prsc, prsa));
        out[47] = r2(f_p90(blks, mins));
        out[48] = r2(f_p90(shb, mins));
        out[49] = r2(f_p90(clr, mins));
        out[50] = r2(f_p90(hdra, mins));
        out[51] = r2(f_p90(hdrw, mins));
        out[52] = r1(f_pct(hdrw, hdra));
        out[53] = r2(f_p90(khdr, mins));
        out[54] = r2(f_p90(posw, mins));
        out[55] = r2(f_p90(posl, mins));
        out[56] = r[46] as f32;
        // Goalkeeping 57..64 (NaN for non-GKs so outfielders never get fake 100th pct on GA/90 = 0.0)
        if is_gk {
            out[57] = r[47] as f32;
            out[58] = r2(f_p90(ga, mins));
            out[59] = r2(f_p90(xgp, mins));
            out[60] = sv_pct;
            out[61] = svh;
            out[62] = svp;
            out[63] = svt;
        }
        // Physical 64..66
        out[64] = r2(f_p90(dist, mins));
        out[65] = r1(f_p90(spr, mins));
        // Derived 66..72
        out[66] = r2(f_p90(gls + ast, mins));
        out[67] = r2(f_p90(xg + xa, mins));
        out[68] = r2(f_p90(npxg + xa, mins));
        out[69] = r2(gls - xg);
        out[70] = r2(ast - xa);
        out[71] = r2(f_p90(posw - posl, mins));
        // Internal Per-90 shares 85..89
        out[85] = r1(f_pct(prgp, pa));
        out[86] = r1(f_pct(kp, pa));
        out[87] = r1(f_pct(opca, cra));
        out[88] = r1(f_pct(ktkl, tkla));
    } else {
        out[0] = 0.0;
        out[1] = fallback_apps as f32;
        out[11] = fallback_goals as f32;
        out[22] = fallback_assists as f32;
        out[4] = fallback_avgr.unwrap_or(f32::NAN);
    }
    // Scouting 72..85
    out[72] = scouting.0;
    out[73] = scouting.1;
    out[74] = scouting.2;
    out[75] = scouting.3;
    out[76] = scouting.4;
    out[77] = scouting.5;
    out[78] = scouting.6;
    out[79] = scouting.7;
    out[80] = scouting.8;
    out[81] = scouting.9;
    out[82] = scouting.10;
    out[83] = scouting.11;
    out[84] = scouting.12;
}

impl StatsSoaCache {
    pub fn build(store: &FmStore) -> Arc<Self> {
        let n = store.count;
        if n == 0 {
            return Arc::new(Self {
                m: 0,
                has_match_stats: false,
                total_with_mins: 0,
                row_idxs: Vec::new(),
                uids: Vec::new(),
                uid_to_pos: HashMap::new(),
                ages: Vec::new(),
                pos_masks: Vec::new(),
                primary_pos: Vec::new(),
                pos_bucket: Vec::new(),
                is_gk: Vec::new(),
                has_ms: Vec::new(),
                names_arena: Vec::new(),
                name_offs: vec![0],
                clubs_arena: Vec::new(),
                club_offs: vec![0],
                folded_arena: Vec::new(),
                folded_offs: vec![0],
                metrics: (0..N_METRICS).map(|_| Vec::new()).collect(),
            });
        }

        // Decode needed FmStore base columns in parallel across CPU cores!
        let mut uids_all = Vec::new();
        let mut cas_all = Vec::new();
        let mut pas_all = Vec::new();
        let mut ages_all = Vec::new();
        let mut vals_all = Vec::new();
        let mut wwk_all = Vec::new();
        let mut ci_all = Vec::new();
        let mut cn_raw = Vec::new();
        let mut nf_raw = Vec::new();
        let mut nr_raw = Vec::new();
        let mut pmasks_all = Vec::new();
        let mut p0_all = Vec::new();
        let mut dp_all = Vec::new();
        let mut pca_all = Vec::new();
        let mut bip_all = Vec::new();
        let mut boop_all = Vec::new();
        let mut pace_all = Vec::new();
        let mut acc_all = Vec::new();
        let mut sta_all = Vec::new();
        let mut jmp_all = Vec::new();
        let mut apps_all = Vec::new();
        let mut goals_all = Vec::new();
        let mut ast_all = Vec::new();
        let mut avgr_all = Vec::new();
        let mut flags_all = Vec::new();
        let mut sb_ridxs = Vec::new();
        let mut sb_fields: Vec<Vec<u16>> = Vec::new();

        std::thread::scope(|s| {
            let h1 = s.spawn(|| (store.dec_uids(), store.dec_ca(), store.dec_ages_bytes()));
            let h2 = s.spawn(|| {
                let ca = store.dec_ca();
                let pa = store.dec_pa(Some(&ca), None);
                let vals = store.dec_value_num(Some(&ca));
                let wwk = store.dec_wage_wk_num(Some(&ca), None);
                (pa, vals, wwk)
            });
            let h3 = s.spawn(|| (store.dec_club_idxs(), store.dec_dict("club_names"), store.dec_names_pair()));
            let h4 = s.spawn(|| {
                let pcols = store.dec_all_pos();
                let mp = store.min_pos_rating;
                let mut pm = vec![0u16; n];
                for k in 0..14 {
                    let bit = 1u16 << k;
                    let col = &pcols[k];
                    for i in 0..n {
                        if col[i] >= mp {
                            pm[i] |= bit;
                        }
                    }
                }
                (pm, pcols[0].clone())
            });
            let h5 = s.spawn(|| (
                store.dec_derived_i16("dev_pct"),
                store.dec_derived_i16("proj_ca"),
                store.dec_derived_i16("best_ip_score"),
                store.dec_derived_i16("best_oop_score"),
            ));
            let h6 = s.spawn(|| (
                store.dec_attr_col(IDX_PACE),
                store.dec_attr_col(IDX_ACC),
                store.dec_attr_col(IDX_STA),
                store.dec_attr_col(IDX_JMP),
            ));
            let h7 = s.spawn(|| {
                let fl = store.dec_flags();
                let ap = store.dec_u16("apps");
                let gl = store.dec_goals_or_assists("goals", Some(&ap));
                let as_ = store.dec_goals_or_assists("assists", Some(&ap));
                let ar = store.dec_avg_rating(Some(&fl));
                (fl, ap, gl, as_, ar)
            });
            let h8 = s.spawn(|| {
                if let Some(ref sb) = store.stats_block {
                    (sb.dec_row_idxs(), sb.dec_all_fields_parallel())
                } else {
                    (Vec::new(), Vec::new())
                }
            });

            let (u, c, a) = h1.join().unwrap();
            uids_all = u; cas_all = c; ages_all = a;
            let (pa, v, w) = h2.join().unwrap();
            pas_all = pa; vals_all = v; wwk_all = w;
            let (ci, cn, (nf, nr)) = h3.join().unwrap();
            ci_all = ci; cn_raw = cn; nf_raw = nf; nr_raw = nr;
            let (pm, p0) = h4.join().unwrap();
            pmasks_all = pm; p0_all = p0;
            let (dp, pc, bi, bo) = h5.join().unwrap();
            dp_all = dp; pca_all = pc; bip_all = bi; boop_all = bo;
            let (p1, p2, p3, p4) = h6.join().unwrap();
            pace_all = p1; acc_all = p2; sta_all = p3; jmp_all = p4;
            let (fl, ap, gl, as_, ar) = h7.join().unwrap();
            flags_all = fl; apps_all = ap; goals_all = gl; ast_all = as_; avgr_all = ar;
            let (ri, sf) = h8.join().unwrap();
            sb_ridxs = ri; sb_fields = sf;
        });

        let rating_scale = store.stats_block.as_ref().map(|b| b.rating_scale as f32).unwrap_or(10.0);

        // Build row list: all active season-stats rows (+ top 4,000 by CA if fewer than 2,500 active)
        let sb_valid_len = if sb_fields.len() == RAW_FIELD_COUNT {
            sb_fields.iter().map(|c| c.len()).min().unwrap_or(0)
        } else {
            0
        };
        let mut active_map: HashMap<u32, usize> = HashMap::with_capacity(sb_ridxs.len());
        let mut chosen: Vec<u32> = Vec::with_capacity(sb_ridxs.len().max(2500));
        for (slot, &ridx) in sb_ridxs.iter().enumerate() {
            if (ridx as usize) < n && slot < sb_valid_len {
                if active_map.insert(ridx, slot).is_none() {
                    chosen.push(ridx);
                }
            }
        }
        if chosen.len() < 2500 {
            let mut by_val: Vec<u32> = (0..n as u32).collect();
            by_val.sort_unstable_by(|&a, &b| {
                vals_all[b as usize]
                    .cmp(&vals_all[a as usize])
                    .then_with(|| uids_all[a as usize].cmp(&uids_all[b as usize]))
            });
            for ridx in by_val.into_iter().take(4000) {
                if !active_map.contains_key(&ridx) {
                    chosen.push(ridx);
                }
            }
        }

        // Privacy-safe default order: minutes desc, then public transfer value desc, then uid asc
        chosen.sort_unstable_by(|&a, &b| {
            let ma = active_map.get(&a).map(|&sl| sb_fields[0][sl]).unwrap_or(0);
            let mb = active_map.get(&b).map(|&sl| sb_fields[0][sl]).unwrap_or(0);
            mb.cmp(&ma)
                .then_with(|| vals_all[b as usize].cmp(&vals_all[a as usize]))
                .then_with(|| uids_all[a as usize].cmp(&uids_all[b as usize]))
        });

        let m = chosen.len();
        let mut uids = Vec::with_capacity(m);
        let mut uid_to_pos = HashMap::with_capacity(m);
        let mut ages = Vec::with_capacity(m);
        let mut pos_masks = Vec::with_capacity(m);
        let mut primary_pos = Vec::with_capacity(m);
        let mut pos_bucket = Vec::with_capacity(m);
        let mut is_gk = Vec::with_capacity(m);
        let mut has_ms = Vec::with_capacity(m);
        let mut total_with_mins = 0usize;

        let nf_sp = split_nul(&nf_raw);
        let nr_sp = split_nul(&nr_raw);
        let cn_sp = split_nul(&cn_raw);

        let mut names_arena = Vec::with_capacity(m * 16);
        let mut name_offs = Vec::with_capacity(m + 1);
        name_offs.push(0u32);
        let mut clubs_arena = Vec::with_capacity(m * 14);
        let mut club_offs = Vec::with_capacity(m + 1);
        club_offs.push(0u32);
        let mut folded_arena = Vec::with_capacity(m * 32);
        let mut folded_offs = Vec::with_capacity(m + 1);
        folded_offs.push(0u32);

        let mut full_nm = Vec::with_capacity(64);
        for (pos_i, &ridx) in chosen.iter().enumerate() {
            let ri = ridx as usize;
            let u = uids_all[ri] as u32;
            uids.push(u);
            uid_to_pos.insert(u, pos_i as u32);
            ages.push(ages_all[ri]);
            let pm = pmasks_all[ri];
            let gk = pm == 1 || p0_all.get(ri).copied().unwrap_or(0) >= 18;
            let pp = primary_pos_from_mask(pm, gk);
            pos_masks.push(pm);
            primary_pos.push(pp);
            pos_bucket.push(pos_bucket_from_primary(pp));
            is_gk.push(if gk { 1 } else { 0 });

            let mins = active_map.get(&ridx).map(|&sl| sb_fields[0][sl]).unwrap_or(0);
            let hms = mins > 0;
            if hms {
                total_with_mins += 1;
            }
            has_ms.push(if hms { 1 } else { 0 });

            full_nm.clear();
            if let Some(a) = nf_sp.get(ri) { full_nm.extend_from_slice(a); }
            if let Some(b) = nr_sp.get(ri) { full_nm.extend_from_slice(b); }
            names_arena.extend_from_slice(&full_nm);
            name_offs.push(names_arena.len() as u32);

            let ci = ci_all[ri] as usize;
            let cn = cn_sp.get(ci).copied().unwrap_or(b"Free Agent");
            let cn_eff = if cn.is_empty() { b"Free Agent".as_slice() } else { cn };
            clubs_arena.extend_from_slice(cn_eff);
            club_offs.push(clubs_arena.len() as u32);

            fold_ascii_diacritic(&full_nm, &mut folded_arena);
            folded_arena.push(0);
            fold_ascii_diacritic(cn_eff, &mut folded_arena);
            folded_offs.push(folded_arena.len() as u32);
        }

        // Compute all 89 f32 metric columns in parallel across cores (disjoint chunks!)
        let mut metrics: Vec<Vec<f32>> = (0..N_METRICS).map(|_| vec![f32::NAN; m]).collect();
        let chosen_ref = &chosen;
        let is_gk_ref = &is_gk;
        let amap_ref = &active_map;
        let sbf_ref = &sb_fields;
        let pca_ref = &pca_all;
        let dp_ref = &dp_all;
        let bip_ref = &bip_all;
        let boop_ref = &boop_all;
        let cas_ref = &cas_all;
        let pas_ref = &pas_all;
        let ages_ref = &ages_all;
        let vals_ref = &vals_all;
        let wwk_ref = &wwk_all;
        let pace_ref = &pace_all;
        let acc_ref = &acc_all;
        let sta_ref = &sta_all;
        let jmp_ref = &jmp_all;
        let fl_ref = &flags_all;
        let ap_ref = &apps_all;
        let gl_ref = &goals_all;
        let as_ref = &ast_all;
        let ar_ref = &avgr_all;

        let n_threads = std::thread::available_parallelism().map(|p| p.get()).unwrap_or(4).min(8);
        let csz = (m + n_threads - 1) / n_threads.max(1);
        let mut chunks_m: Vec<(usize, Vec<[f32; N_METRICS]>)> = Vec::with_capacity(n_threads);
        std::thread::scope(|s| {
            let mut hs = Vec::new();
            let mut st_i = 0usize;
            while st_i < m {
                let en_i = (st_i + csz).min(m);
                hs.push(s.spawn(move || {
                    let mut buf = vec![[f32::NAN; N_METRICS]; en_i - st_i];
                    for (loc_i, &ridx) in chosen_ref[st_i..en_i].iter().enumerate() {
                        let ri = ridx as usize;
                        let raw_arr = amap_ref.get(&ridx).map(|&sl| {
                            let mut a = [0u16; RAW_FIELD_COUNT];
                            for f in 0..RAW_FIELD_COUNT {
                                a[f] = sbf_ref[f][sl];
                            }
                            a
                        });
                        let pca_v = if ri < pca_ref.len() && pca_ref[ri] != DEV_NONE { pca_ref[ri] as f32 * 0.01 } else { f32::NAN };
                        let dp_v = if ri < dp_ref.len() && dp_ref[ri] != DEV_NONE { dp_ref[ri] as f32 * 0.01 } else { f32::NAN };
                        let bip_v = if ri < bip_ref.len() && bip_ref[ri] != SCORE_NONE { bip_ref[ri] as f32 * 0.1 } else { f32::NAN };
                        let boop_v = if ri < boop_ref.len() && boop_ref[ri] != SCORE_NONE { boop_ref[ri] as f32 * 0.1 } else { f32::NAN };
                        let pa_v = if pas_ref[ri] >= 0 { pas_ref[ri] as f32 } else { f32::NAN };
                        let age_v = if ages_ref[ri] != 0xFF { ages_ref[ri] as f32 } else { f32::NAN };
                        let val_v = if vals_ref[ri] > 0 { vals_ref[ri] as f32 } else { f32::NAN };
                        let wwk_v = if wwk_ref[ri] > 0 { wwk_ref[ri] as f32 } else { f32::NAN };
                        let fb_ar = if (fl_ref[ri] & crate::store::FLAG_AVGR_NONE) == 0 { Some(ar_ref[ri] as f32 * 0.01) } else { None };
                        fill_row_metrics(
                            &mut buf[loc_i],
                            raw_arr.as_ref(),
                            is_gk_ref[st_i + loc_i] != 0,
                            rating_scale,
                            ap_ref[ri],
                            gl_ref[ri],
                            as_ref[ri],
                            fb_ar,
                            (
                                pca_v, cas_ref[ri] as f32, pa_v, bip_v, boop_v, dp_v, age_v,
                                val_v, wwk_v,
                                pace_ref[ri] as f32, acc_ref[ri] as f32, sta_ref[ri] as f32, jmp_ref[ri] as f32,
                            ),
                        );
                    }
                    (st_i, buf)
                }));
                st_i = en_i;
            }
            for h in hs {
                chunks_m.push(h.join().unwrap());
            }
        });
        for (st_i, rows_m) in chunks_m {
            for (loc_i, row) in rows_m.into_iter().enumerate() {
                let gi = st_i + loc_i;
                for k in 0..N_METRICS {
                    metrics[k][gi] = row[k];
                }
            }
        }

        Arc::new(Self {
            m,
            has_match_stats: total_with_mins > 0,
            total_with_mins,
            row_idxs: chosen,
            uids,
            uid_to_pos,
            ages,
            pos_masks,
            primary_pos,
            pos_bucket,
            is_gk,
            has_ms,
            names_arena,
            name_offs,
            clubs_arena,
            club_offs,
            folded_arena,
            folded_offs,
            metrics,
        })
    }

    #[inline]
    pub fn name_slice(&self, i: usize) -> &[u8] {
        &self.names_arena[self.name_offs[i] as usize..self.name_offs[i + 1] as usize]
    }

    #[inline]
    pub fn club_slice(&self, i: usize) -> &[u8] {
        &self.clubs_arena[self.club_offs[i] as usize..self.club_offs[i + 1] as usize]
    }

    #[inline]
    pub fn folded_name_slice(&self, i: usize) -> &[u8] {
        let s = &self.folded_arena[self.folded_offs[i] as usize..self.folded_offs[i + 1] as usize];
        match s.iter().position(|&b| b == 0) {
            Some(p) => &s[..p],
            None => s,
        }
    }

    #[inline]
    pub fn folded_club_slice(&self, i: usize) -> &[u8] {
        let s = &self.folded_arena[self.folded_offs[i] as usize..self.folded_offs[i + 1] as usize];
        match s.iter().position(|&b| b == 0) {
            Some(p) => &s[p + 1..],
            None => b"",
        }
    }

    #[inline]
    fn filter_indices(
        &self,
        min_mins: f32,
        sl_set: &HashSet<u32>,
        sl_only: bool,
        pos_mask_filter: u16,
        query_folded: &[u8],
        allowed_set: Option<&HashSet<u32>>,
    ) -> Vec<u32> {
        let m = self.m;
        if m == 0 {
            return Vec::new();
        }
        if let Some(aset) = allowed_set {
            if aset.is_empty() {
                return Vec::new();
            }
        }
        let mins_col = &self.metrics[0];
        let n_threads = std::thread::available_parallelism().map(|p| p.get()).unwrap_or(4).min(8);
        if m < 1024 || n_threads <= 1 {
            let mut out = Vec::with_capacity(m);
            for i in 0..m {
                if min_mins > 0.0 && !(mins_col[i] >= min_mins) { continue; }
                if let Some(aset) = allowed_set {
                    if !aset.contains(&self.uids[i]) { continue; }
                }
                if sl_only && !sl_set.contains(&self.uids[i]) { continue; }
                if pos_mask_filter != 0 && (self.pos_masks[i] & pos_mask_filter) == 0 { continue; }
                if !query_folded.is_empty() {
                    let hay = &self.folded_arena[self.folded_offs[i] as usize..self.folded_offs[i + 1] as usize];
                    if !contains_subslice(hay, query_folded) { continue; }
                }
                out.push(i as u32);
            }
            return out;
        }
        let csz = (m + n_threads - 1) / n_threads;
        let mut parts: Vec<Vec<u32>> = Vec::with_capacity(n_threads);
        std::thread::scope(|s| {
            let mut hs = Vec::new();
            let mut st = 0usize;
            while st < m {
                let en = (st + csz).min(m);
                hs.push(s.spawn(move || {
                    let mut loc = Vec::with_capacity(en - st);
                    for i in st..en {
                        if min_mins > 0.0 && !(mins_col[i] >= min_mins) { continue; }
                        if let Some(aset) = allowed_set {
                            if !aset.contains(&self.uids[i]) { continue; }
                        }
                        if sl_only && !sl_set.contains(&self.uids[i]) { continue; }
                        if pos_mask_filter != 0 && (self.pos_masks[i] & pos_mask_filter) == 0 { continue; }
                        if !query_folded.is_empty() {
                            let hay = &self.folded_arena[self.folded_offs[i] as usize..self.folded_offs[i + 1] as usize];
                            if !contains_subslice(hay, query_folded) { continue; }
                        }
                        loc.push(i as u32);
                    }
                    loc
                }));
                st = en;
            }
            for h in hs {
                parts.push(h.join().unwrap());
            }
        });
        let total: usize = parts.iter().map(|v| v.len()).sum();
        let mut out = Vec::with_capacity(total);
        for v in parts {
            out.extend_from_slice(&v);
        }
        out
    }
}

#[inline]
fn pct_in_sorted(sorted: &[f32], val: f32, higher_is_better: bool) -> f32 {
    let n = sorted.len();
    if n == 0 {
        return 50.0;
    }
    if n == 1 {
        if (val - sorted[0]).abs() <= 1e-9 {
            return 50.0;
        }
        let mut p = if val > sorted[0] { 100.0 } else { 0.0 };
        if !higher_is_better {
            p = 100.0 - p;
        }
        return p;
    }
    let lo = sorted.partition_point(|&x| x < val);
    let hi = sorted.partition_point(|&x| x <= val);
    let rank = 0.5 * (lo + hi) as f32;
    let mut p = (rank / n as f32) * 100.0;
    if !higher_is_better {
        p = 100.0 - p;
    }
    p.clamp(0.0, 100.0)
}

#[inline]
fn minmax_norm_f32(lo: f32, hi: f32, val: f32, higher_is_better: bool) -> f32 {
    let span = hi - lo;
    if span <= 1e-9 {
        return 0.5;
    }
    let mut t = (val - lo) / span;
    if !higher_is_better {
        t = 1.0 - t;
    }
    t.clamp(0.0, 1.0)
}

// ---------------------------------------------------------------------------
// 3. Parallel Analytics Queries (Table, Scatter, Player Modal, Compare Search)
// ---------------------------------------------------------------------------

/// Filter + Parallel Cohort Percentiles + Sort -> Flat zero-dict binary buffer for _StatsTableModel.
#[allow(clippy::too_many_arguments)]
pub fn query_table_packed(
    cache: &StatsSoaCache,
    min_mins: u32,
    sl_uids: &[u32],
    sl_only: bool,
    pos_mask_filter: u16,
    query_utf8: &[u8],
    stat_ids: &[u8],
    sort_col: i32, // -4=name, -3=club, -2=age, -1=pos, 0..n_cols-1=stat_ids[sort_col]
    sort_desc: bool,
    sort_by_pct: bool,
    vs_same_pos: bool,
    allowed_uids: Option<&[u32]>,
) -> Vec<u8> {
    let sl_set: HashSet<u32> = sl_uids.iter().copied().collect();
    let allowed_set: Option<HashSet<u32>> = allowed_uids.map(|s| s.iter().copied().collect());
    let mut q_fold = Vec::new();
    let q_trim = String::from_utf8_lossy(query_utf8).trim().as_bytes().to_vec();
    if !q_trim.is_empty() {
        fold_ascii_diacritic(&q_trim, &mut q_fold);
    }

    let matched = cache.filter_indices(
        min_mins as f32,
        &sl_set,
        sl_only,
        pos_mask_filter,
        &q_fold,
        allowed_set.as_ref(),
    );
    let n_m = matched.len();
    let n_cols = stat_ids.len();

    // Parallel percentile computation for all visible stat columns (bounded thread pool <= 8!)
    let mut pcts_col: Vec<Vec<u8>> = vec![vec![255u8; n_m]; n_cols];
    if n_m > 0 && n_cols > 0 {
        let matched_ref = &matched;
        let n_threads = std::thread::available_parallelism()
            .map(|p| p.get())
            .unwrap_or(4)
            .min(8)
            .min(n_cols);
        let mut chunks: Vec<Vec<(usize, Vec<u8>)>> = Vec::with_capacity(n_threads);
        std::thread::scope(|s| {
            let mut hs = Vec::with_capacity(n_threads);
            for wid in 0..n_threads {
                hs.push(s.spawn(move || {
                    let mut loc = Vec::new();
                    let mut c_i = wid;
                    while c_i < n_cols {
                        let sid = stat_ids[c_i] as usize;
                        let mut out_p = vec![255u8; n_m];
                        if sid < N_METRICS {
                            let col = &cache.metrics[sid];
                            let hib = HIGHER_IS_BETTER[sid];
                            if !vs_same_pos {
                                let mut vals: Vec<f32> = Vec::with_capacity(n_m);
                                for &mi in matched_ref {
                                    let v = col[mi as usize];
                                    if v.is_finite() {
                                        vals.push(v);
                                    }
                                }
                                vals.sort_unstable_by(|a, b| a.total_cmp(b));
                                for (r, &mi) in matched_ref.iter().enumerate() {
                                    let v = col[mi as usize];
                                    if v.is_finite() {
                                        out_p[r] = pct_in_sorted(&vals, v, hib).round().clamp(0.0, 100.0) as u8;
                                    }
                                }
                            } else {
                                let mut bvals: [Vec<f32>; 4] = Default::default();
                                for &mi in matched_ref {
                                    let v = col[mi as usize];
                                    if v.is_finite() {
                                        let bk = (cache.pos_bucket[mi as usize] as usize).min(3);
                                        bvals[bk].push(v);
                                    }
                                }
                                for bv in &mut bvals {
                                    bv.sort_unstable_by(|a, b| a.total_cmp(b));
                                }
                                for (r, &mi) in matched_ref.iter().enumerate() {
                                    let v = col[mi as usize];
                                    if v.is_finite() {
                                        let bk = (cache.pos_bucket[mi as usize] as usize).min(3);
                                        out_p[r] = pct_in_sorted(&bvals[bk], v, hib).round().clamp(0.0, 100.0) as u8;
                                    }
                                }
                            }
                        }
                        loc.push((c_i, out_p));
                        c_i += n_threads;
                    }
                    loc
                }));
            }
            for h in hs {
                chunks.push(h.join().unwrap());
            }
        });
        for chunk in chunks {
            for (c_i, p) in chunk {
                pcts_col[c_i] = p;
            }
        }
    }

    // Sort row permutation `ord` in Rust (supports raw AND displayed percentile sorting + case-insensitive club!)
    let mut ord: Vec<usize> = (0..n_m).collect();
    if n_m > 1 {
        if sort_col == -4 {
            ord.sort_unstable_by(|&ra, &rb| {
                let a = matched[ra] as usize;
                let b = matched[rb] as usize;
                let fa = cache.folded_name_slice(a);
                let fb = cache.folded_name_slice(b);
                if sort_desc { fb.cmp(fa) } else { fa.cmp(fb) }
            });
        } else if sort_col == -3 {
            ord.sort_unstable_by(|&ra, &rb| {
                let a = matched[ra] as usize;
                let b = matched[rb] as usize;
                let ca = cache.folded_club_slice(a);
                let cb = cache.folded_club_slice(b);
                (if sort_desc { cb.cmp(ca) } else { ca.cmp(cb) })
                    .then_with(|| cache.folded_name_slice(a).cmp(cache.folded_name_slice(b)))
            });
        } else if sort_col == -2 {
            ord.sort_unstable_by(|&ra, &rb| {
                let a = matched[ra] as usize;
                let b = matched[rb] as usize;
                let aa = cache.ages[a];
                let ab = cache.ages[b];
                let va = if aa == 0xFF { if sort_desc { -1i32 } else { 999 } } else { aa as i32 };
                let vb = if ab == 0xFF { if sort_desc { -1i32 } else { 999 } } else { ab as i32 };
                (if sort_desc { vb.cmp(&va) } else { va.cmp(&vb) })
                    .then_with(|| cache.folded_name_slice(a).cmp(cache.folded_name_slice(b)))
            });
        } else if sort_col == -1 {
            ord.sort_unstable_by(|&ra, &rb| {
                let a = matched[ra] as usize;
                let b = matched[rb] as usize;
                let pa = cache.primary_pos[a];
                let pb = cache.primary_pos[b];
                (if sort_desc { pb.cmp(&pa) } else { pa.cmp(&pb) })
                    .then_with(|| cache.folded_name_slice(a).cmp(cache.folded_name_slice(b)))
            });
        } else if sort_col >= 0 && (sort_col as usize) < n_cols && (stat_ids[sort_col as usize] as usize) < N_METRICS {
            let sc = sort_col as usize;
            let sid = stat_ids[sc] as usize;
            let col = &cache.metrics[sid];
            let hib = HIGHER_IS_BETTER[sid];
            if sort_by_pct {
                let pcol = &pcts_col[sc];
                let raw_desc = if hib { sort_desc } else { !sort_desc };
                let sent = if raw_desc { f32::NEG_INFINITY } else { f32::INFINITY };
                ord.sort_unstable_by(|&ra, &rb| {
                    let a = matched[ra] as usize;
                    let b = matched[rb] as usize;
                    let pa_raw = pcol[ra];
                    let pb_raw = pcol[rb];
                    let pa = if pa_raw == 255 { if sort_desc { -1i32 } else { 999 } } else { pa_raw as i32 };
                    let pb = if pb_raw == 255 { if sort_desc { -1i32 } else { 999 } } else { pb_raw as i32 };
                    let cmp_p = if sort_desc { pb.cmp(&pa) } else { pa.cmp(&pb) };
                    cmp_p
                        .then_with(|| {
                            let va = col[a];
                            let vb = col[b];
                            let fa = if va.is_finite() { va } else { sent };
                            let fb = if vb.is_finite() { vb } else { sent };
                            if raw_desc { fb.total_cmp(&fa) } else { fa.total_cmp(&fb) }
                        })
                        .then_with(|| cache.folded_name_slice(a).cmp(cache.folded_name_slice(b)))
                });
            } else {
                let sent = if sort_desc { f32::NEG_INFINITY } else { f32::INFINITY };
                ord.sort_unstable_by(|&ra, &rb| {
                    let a = matched[ra] as usize;
                    let b = matched[rb] as usize;
                    let va = col[a];
                    let vb = col[b];
                    let fa = if va.is_finite() { va } else { sent };
                    let fb = if vb.is_finite() { vb } else { sent };
                    (if sort_desc { fb.total_cmp(&fa) } else { fa.total_cmp(&fb) })
                        .then_with(|| cache.folded_name_slice(a).cmp(cache.folded_name_slice(b)))
                });
            }
        } else {
            // Masked or out-of-range sort_col: fall back to deterministic privacy-safe name sort
            ord.sort_unstable_by(|&ra, &rb| {
                let a = matched[ra] as usize;
                let b = matched[rb] as usize;
                cache.folded_name_slice(a).cmp(cache.folded_name_slice(b))
            });
        }
    }

    // Pack flat binary payload for zero-dict Python memoryview model:
    // Header (16 bytes): total_m:u32, n_matched:u32, n_cols:u32, has_ms:u8, pad[3]
    // uids:[u32; n_m], ages:[u8; n_m], pos_masks:[u16; n_m],
    // vals:[f32; n_m * n_cols] (row-major), pcts:[u8; n_m * n_cols] (row-major),
    // name_offs:[u32; n_m+1], names_len:u32, names_bytes, club_offs:[u32; n_m+1], clubs_len:u32, clubs_bytes
    let mut name_bytes = Vec::with_capacity(n_m * 16);
    let mut name_offs = Vec::with_capacity(n_m + 1);
    name_offs.push(0u32);
    let mut club_bytes = Vec::with_capacity(n_m * 14);
    let mut club_offs = Vec::with_capacity(n_m + 1);
    club_offs.push(0u32);
    for &r in &ord {
        let i = matched[r] as usize;
        name_bytes.extend_from_slice(cache.name_slice(i));
        name_offs.push(name_bytes.len() as u32);
        club_bytes.extend_from_slice(cache.club_slice(i));
        club_offs.push(club_bytes.len() as u32);
    }

    let est = 24 + n_m * (4 + 1 + 2 + n_cols * 5 + 8) + name_bytes.len() + club_bytes.len();
    let mut out = Vec::with_capacity(est);
    out.extend_from_slice(&(cache.m as u32).to_le_bytes());
    out.extend_from_slice(&(n_m as u32).to_le_bytes());
    out.extend_from_slice(&(n_cols as u32).to_le_bytes());
    out.push(if cache.has_match_stats { 1 } else { 0 });
    out.extend_from_slice(&[0u8; 3]);

    for &r in &ord {
        out.extend_from_slice(&cache.uids[matched[r] as usize].to_le_bytes());
    }
    for &r in &ord {
        out.push(cache.ages[matched[r] as usize]);
    }
    for &r in &ord {
        out.extend_from_slice(&cache.pos_masks[matched[r] as usize].to_le_bytes());
    }
    for &r in &ord {
        let i = matched[r] as usize;
        for &sid in stat_ids {
            let v = if (sid as usize) < N_METRICS { cache.metrics[sid as usize][i] } else { f32::NAN };
            out.extend_from_slice(&v.to_le_bytes());
        }
    }
    for &r in &ord {
        for c_i in 0..n_cols {
            out.push(pcts_col[c_i][r]);
        }
    }
    for &off in &name_offs {
        out.extend_from_slice(&off.to_le_bytes());
    }
    out.extend_from_slice(&(name_bytes.len() as u32).to_le_bytes());
    out.extend_from_slice(&name_bytes);
    for &off in &club_offs {
        out.extend_from_slice(&off.to_le_bytes());
    }
    out.extend_from_slice(&(club_bytes.len() as u32).to_le_bytes());
    out.extend_from_slice(&club_bytes);
    out
}

/// Parallel Scatter filter + bounds + mean crosshairs + Pareto outlier labels -> tiny flat binary buffer!
#[allow(clippy::too_many_arguments)]
pub fn query_scatter_packed(
    cache: &StatsSoaCache,
    min_mins: u32,
    sl_uids: &[u32],
    sl_only: bool,
    pos_mask_filter: u16,
    query_utf8: &[u8],
    x_stat: u8,
    y_stat: u8,
    has_xmin: bool, xmin_ov: f32,
    has_xmax: bool, xmax_ov: f32,
    has_ymin: bool, ymin_ov: f32,
    has_ymax: bool, ymax_ov: f32,
    allowed_uids: Option<&[u32]>,
) -> Vec<u8> {
    let sl_set: HashSet<u32> = sl_uids.iter().copied().collect();
    let allowed_set: Option<HashSet<u32>> = allowed_uids.map(|s| s.iter().copied().collect());
    let mut q_fold = Vec::new();
    let q_trim = String::from_utf8_lossy(query_utf8).trim().as_bytes().to_vec();
    if !q_trim.is_empty() {
        fold_ascii_diacritic(&q_trim, &mut q_fold);
    }
    let has_xmin = has_xmin && xmin_ov.is_finite();
    let has_xmax = has_xmax && xmax_ov.is_finite();
    let has_ymin = has_ymin && ymin_ov.is_finite();
    let has_ymax = has_ymax && ymax_ov.is_finite();
    let (xmin_ov, xmax_ov) = if has_xmin && has_xmax && xmin_ov > xmax_ov {
        (xmax_ov, xmin_ov)
    } else {
        (xmin_ov, xmax_ov)
    };
    let (ymin_ov, ymax_ov) = if has_ymin && has_ymax && ymin_ov > ymax_ov {
        (ymax_ov, ymin_ov)
    } else {
        (ymin_ov, ymax_ov)
    };

    let matched = cache.filter_indices(
        min_mins as f32,
        &sl_set,
        sl_only,
        pos_mask_filter,
        &q_fold,
        allowed_set.as_ref(),
    );

    if (x_stat as usize) >= N_METRICS || (y_stat as usize) >= N_METRICS {
        let mut out = Vec::with_capacity(40);
        out.extend_from_slice(&0u32.to_le_bytes());
        out.extend_from_slice(&0u32.to_le_bytes());
        out.push(if cache.has_match_stats { 1 } else { 0 });
        out.extend_from_slice(&[0u8; 3]);
        for v in [0.0f32, 1.0f32, 0.0f32, 1.0f32, 0.5f32, 0.5f32] {
            out.extend_from_slice(&v.to_le_bytes());
        }
        out.extend_from_slice(&0u32.to_le_bytes());
        return out;
    }

    let x_col = &cache.metrics[x_stat as usize];
    let y_col = &cache.metrics[y_stat as usize];
    let mut pts_i: Vec<u32> = Vec::with_capacity(matched.len());
    let mut xs: Vec<f32> = Vec::with_capacity(matched.len());
    let mut ys: Vec<f32> = Vec::with_capacity(matched.len());
    let mut xmin = f32::INFINITY;
    let mut xmax = f32::NEG_INFINITY;
    let mut ymin = f32::INFINITY;
    let mut ymax = f32::NEG_INFINITY;
    let mut xsum = 0.0f64;
    let mut ysum = 0.0f64;

    for mi in matched {
        let i = mi as usize;
        let fx = x_col[i];
        let fy = y_col[i];
        if !(fx.is_finite() && fy.is_finite()) { continue; }
        if has_xmin && fx < xmin_ov { continue; }
        if has_xmax && fx > xmax_ov { continue; }
        if has_ymin && fy < ymin_ov { continue; }
        if has_ymax && fy > ymax_ov { continue; }
        pts_i.push(mi);
        xs.push(fx);
        ys.push(fy);
        if fx < xmin { xmin = fx; }
        if fx > xmax { xmax = fx; }
        if fy < ymin { ymin = fy; }
        if fy > ymax { ymax = fy; }
        xsum += fx as f64;
        ysum += fy as f64;
    }

    let n_pts = pts_i.len();
    let (bx0, bx1, by0, by1, xmean, ymean) = if n_pts > 0 {
        let mut x0 = if has_xmin { xmin_ov } else { xmin };
        let mut x1 = if has_xmax { xmax_ov } else { xmax };
        let mut y0 = if has_ymin { ymin_ov } else { ymin };
        let mut y1 = if has_ymax { ymax_ov } else { ymax };
        if (x1 - x0).abs() < 1e-6 {
            x0 -= 0.5; x1 += 0.5;
        } else {
            let px = (x1 - x0) * 0.045;
            if !has_xmin { x0 = if x0 >= 0.0 { (x0 - px).max(0.0) } else { x0 - px }; }
            if !has_xmax { x1 += px; }
        }
        if (y1 - y0).abs() < 1e-6 {
            y0 -= 0.5; y1 += 0.5;
        } else {
            let py = (y1 - y0) * 0.06;
            if !has_ymin { y0 = if y0 >= 0.0 { (y0 - py).max(0.0) } else { y0 - py }; }
            if !has_ymax { y1 += py; }
        }
        (x0, x1, y0, y1, (xsum / n_pts as f64) as f32, (ysum / n_pts as f64) as f32)
    } else {
        (0.0, 1.0, 0.0, 1.0, 0.5, 0.5)
    };

    // Select top-18 Pareto outliers + up to 10 shortlisted players for clean labels
    let mut sl_pt_idxs: Vec<usize> = Vec::new();
    for (pi, &mi) in pts_i.iter().enumerate() {
        if sl_set.contains(&cache.uids[mi as usize]) {
            sl_pt_idxs.push(pi);
        }
    }
    let x_span = (bx1 - bx0).max(1e-9);
    let y_span = (by1 - by0).max(1e-9);
    let x_hib = HIGHER_IS_BETTER[(x_stat as usize).min(N_METRICS - 1)];
    let y_hib = HIGHER_IS_BETTER[(y_stat as usize).min(N_METRICS - 1)];
    let mut scored: Vec<(f32, usize)> = (0..n_pts).map(|pi| {
        let mut nx = (xs[pi] - bx0) / x_span;
        let mut ny = (ys[pi] - by0) / y_span;
        if !x_hib { nx = 1.0 - nx; }
        if !y_hib { ny = 1.0 - ny; }
        (nx + ny + nx.max(ny) * 0.45, pi)
    }).collect();
    let keep = scored.len().min(18);
    if keep > 0 && keep < scored.len() {
        scored.select_nth_unstable_by(keep - 1, |a, b| b.0.total_cmp(&a.0));
        scored.truncate(keep);
    }
    scored.sort_unstable_by(|a, b| b.0.total_cmp(&a.0));

    let mut label_pts: Vec<usize> = Vec::with_capacity(28);
    let mut seen_l: HashSet<usize> = HashSet::with_capacity(32);
    for &pi in sl_pt_idxs.iter().take(10) {
        if seen_l.insert(pi) { label_pts.push(pi); }
    }
    for &(_, pi) in &scored {
        if seen_l.insert(pi) { label_pts.push(pi); }
    }

    // Binary response:
    // total_m:u32, n_pts:u32, has_ms:u8, pad[3], bx0/bx1/by0/by1/xmean/ymean: 6*f32
    // uids:[u32; n_pts], buckets:[u8; n_pts], xs:[f32; n_pts], ys:[f32; n_pts]
    // n_labels:u32, then per label: pt_idx:u32, is_sl:u8, name_len:u16, name_bytes
    let mut out = Vec::with_capacity(64 + n_pts * 13 + label_pts.len() * 24);
    out.extend_from_slice(&(cache.m as u32).to_le_bytes());
    out.extend_from_slice(&(n_pts as u32).to_le_bytes());
    out.push(if cache.has_match_stats { 1 } else { 0 });
    out.extend_from_slice(&[0u8; 3]);
    for v in [bx0, bx1, by0, by1, xmean, ymean] {
        out.extend_from_slice(&v.to_le_bytes());
    }
    for &mi in &pts_i {
        out.extend_from_slice(&cache.uids[mi as usize].to_le_bytes());
    }
    for &mi in &pts_i {
        out.push(cache.pos_bucket[mi as usize]);
    }
    for &fx in &xs {
        out.extend_from_slice(&fx.to_le_bytes());
    }
    for &fy in &ys {
        out.extend_from_slice(&fy.to_le_bytes());
    }
    out.extend_from_slice(&(label_pts.len() as u32).to_le_bytes());
    for pi in label_pts {
        let mi = pts_i[pi] as usize;
        let nm = cache.name_slice(mi);
        out.extend_from_slice(&(pi as u32).to_le_bytes());
        out.push(if sl_set.contains(&cache.uids[mi]) { 1 } else { 0 });
        out.extend_from_slice(&(nm.len().min(65535) as u16).to_le_bytes());
        out.extend_from_slice(&nm[..nm.len().min(65535)]);
    }
    out
}

/// Instant O(1) player brief lookup for Scatter hover tooltips (name, club, age, pos_mask, minutes).
pub fn query_player_brief_packed(cache: &StatsSoaCache, uid: u32) -> Vec<u8> {
    let mut out = Vec::with_capacity(80);
    if let Some(&pos) = cache.uid_to_pos.get(&uid) {
        let i = pos as usize;
        let nm = cache.name_slice(i);
        let cl = cache.club_slice(i);
        out.push(1);
        out.push(cache.ages[i]);
        out.extend_from_slice(&cache.pos_masks[i].to_le_bytes());
        let mins = if cache.metrics[0][i].is_finite() { cache.metrics[0][i] as u32 } else { 0 };
        out.extend_from_slice(&mins.to_le_bytes());
        let nl = nm.len().min(u16::MAX as usize);
        let cl_len = cl.len().min(u16::MAX as usize);
        out.extend_from_slice(&(nl as u16).to_le_bytes());
        out.extend_from_slice(&nm[..nl]);
        out.extend_from_slice(&(cl_len as u16).to_le_bytes());
        out.extend_from_slice(&cl[..cl_len]);
    } else {
        out.push(0);
    }
    out
}

/// Extract a single player's full 89-metric record + bio (works for ALL 44,658 players, even 0-min players!).
struct PlayerFullData {
    uid: u32,
    age: u8,
    pos_mask: u16,
    primary_pos: u8,
    pos_bucket: u8,
    is_gk: bool,
    has_ms: bool,
    name: Vec<u8>,
    club: Vec<u8>,
    metrics: [f32; N_METRICS],
}

fn load_single_player(store: &FmStore, cache: &StatsSoaCache, uid: u32) -> Option<PlayerFullData> {
    if let Some(&pos) = cache.uid_to_pos.get(&uid) {
        let i = pos as usize;
        let mut metrics = [f32::NAN; N_METRICS];
        for k in 0..N_METRICS {
            metrics[k] = cache.metrics[k][i];
        }
        return Some(PlayerFullData {
            uid,
            age: cache.ages[i],
            pos_mask: cache.pos_masks[i],
            primary_pos: cache.primary_pos[i],
            pos_bucket: cache.pos_bucket[i],
            is_gk: cache.is_gk[i] != 0,
            has_ms: cache.has_ms[i] != 0,
            name: cache.name_slice(i).to_vec(),
            club: cache.club_slice(i).to_vec(),
            metrics,
        });
    }
    // Fallback: player not in StatsSoaCache (0 mins & outside top 4000) -> hydrate 1 row from FmStore!
    let ridx = store.find_uid(uid as i64);
    if ridx < 0 {
        return None;
    }
    let ri = ridx as usize;
    let pcols = store.dec_all_pos();
    let mp = store.min_pos_rating;
    let mut pm = 0u16;
    for k in 0..14 {
        if pcols[k][ri] >= mp { pm |= 1u16 << k; }
    }
    let gk = pm == 1 || pcols[0].get(ri).copied().unwrap_or(0) >= 18;
    let pp = primary_pos_from_mask(pm, gk);
    let ca = store.dec_ca();
    let pa = store.dec_pa(Some(&ca), None);
    let ages = store.dec_ages_bytes();
    let vals = store.dec_value_num(Some(&ca));
    let wwk = store.dec_wage_wk_num(Some(&ca), None);
    let dp = store.dec_derived_i16("dev_pct");
    let pca = store.dec_derived_i16("proj_ca");
    let bip = store.dec_derived_i16("best_ip_score");
    let boop = store.dec_derived_i16("best_oop_score");
    let pace = store.dec_attr_col(IDX_PACE);
    let acc = store.dec_attr_col(IDX_ACC);
    let sta = store.dec_attr_col(IDX_STA);
    let jmp = store.dec_attr_col(IDX_JMP);
    let fl = store.dec_flags();
    let ap = store.dec_u16("apps");
    let gl = store.dec_goals_or_assists("goals", Some(&ap));
    let as_ = store.dec_goals_or_assists("assists", Some(&ap));
    let ar = store.dec_avg_rating(Some(&fl));
    let (nf, nr) = store.dec_names_pair();
    let ci = store.dec_club_idxs();
    let cn_raw = store.dec_dict("club_names");
    let mut nm = Vec::new();
    if let Some(a) = split_nul(&nf).get(ri) { nm.extend_from_slice(a); }
    if let Some(b) = split_nul(&nr).get(ri) { nm.extend_from_slice(b); }
    let cn = split_nul(&cn_raw).get(ci[ri] as usize).copied().unwrap_or(b"Free Agent");
    let club = if cn.is_empty() { b"Free Agent".to_vec() } else { cn.to_vec() };

    let mut metrics = [f32::NAN; N_METRICS];
    let pca_v = if ri < pca.len() && pca[ri] != DEV_NONE { pca[ri] as f32 * 0.01 } else { f32::NAN };
    let dp_v = if ri < dp.len() && dp[ri] != DEV_NONE { dp[ri] as f32 * 0.01 } else { f32::NAN };
    let bip_v = if ri < bip.len() && bip[ri] != SCORE_NONE { bip[ri] as f32 * 0.1 } else { f32::NAN };
    let boop_v = if ri < boop.len() && boop[ri] != SCORE_NONE { boop[ri] as f32 * 0.1 } else { f32::NAN };
    let pa_v = if pa[ri] >= 0 { pa[ri] as f32 } else { f32::NAN };
    let age_v = if ages[ri] != 0xFF { ages[ri] as f32 } else { f32::NAN };
    let val_v = if vals[ri] > 0 { vals[ri] as f32 } else { f32::NAN };
    let wwk_v = if wwk[ri] > 0 { wwk[ri] as f32 } else { f32::NAN };
    let fb_ar = if (fl[ri] & crate::store::FLAG_AVGR_NONE) == 0 { Some(ar[ri] as f32 * 0.01) } else { None };
    fill_row_metrics(
        &mut metrics,
        None,
        gk,
        10.0,
        ap[ri],
        gl[ri],
        as_[ri],
        fb_ar,
        (
            pca_v, ca[ri] as f32, pa_v, bip_v, boop_v, dp_v, age_v,
            val_v, wwk_v, pace[ri] as f32, acc[ri] as f32, sta[ri] as f32, jmp[ri] as f32,
        ),
    );
    Some(PlayerFullData {
        uid,
        age: ages[ri],
        pos_mask: pm,
        primary_pos: pp,
        pos_bucket: pos_bucket_from_primary(pp),
        is_gk: gk,
        has_ms: false,
        name: nm,
        club,
        metrics,
    })
}

/// Complete Player Stats / Compare Modal analytics computed in parallel Rust (< 1.5 ms!).
/// cohort_mode: 0=same_pos, 1=same_bucket, 2=all, 3=shortlist
#[allow(clippy::too_many_arguments)]
pub fn query_player_modal_packed(
    store: &FmStore,
    cache: &StatsSoaCache,
    uid1: u32,
    uid2: u32, // 0 = single player mode
    cohort_mode: u8,
    sl_uids: &[u32],
    bench_ids: &[u8],
    radar_ids: &[u8],
) -> Vec<u8> {
    let p1 = match load_single_player(store, cache, uid1) {
        Some(p) => p,
        None => return vec![0u8],
    };
    let p2 = if uid2 > 0 { load_single_player(store, cache, uid2) } else { None };
    let sl_set: HashSet<u32> = sl_uids.iter().copied().collect();

    // Build peer cohort (prefer >= 270 mins, fallback >= 90 mins when player has match stats)
    let mins_col = &cache.metrics[0];
    let mut base: Vec<u32> = if p1.has_ms {
        let b270: Vec<u32> = (0..cache.m as u32).filter(|&i| mins_col[i as usize] >= 270.0).collect();
        if b270.len() >= 30 {
            b270
        } else {
            (0..cache.m as u32).filter(|&i| mins_col[i as usize] >= 90.0).collect()
        }
    } else {
        (0..cache.m as u32).collect()
    };
    if base.is_empty() {
        base = (0..cache.m as u32).collect();
    }

    let ppos = p1.primary_pos;
    let pbit = 1u16 << ppos;
    let pbuk = p1.pos_bucket;
    let (cohort, resolved_mode): (Vec<u32>, u8) = {
        let mut mode = cohort_mode;
        let mut chosen_c: Option<(Vec<u32>, u8)> = None;
        if mode == 0 {
            let sub: Vec<u32> = base.iter().copied().filter(|&i| {
                cache.primary_pos[i as usize] == ppos || (cache.pos_masks[i as usize] & pbit) != 0
            }).collect();
            if sub.len() >= 12 {
                chosen_c = Some((sub, 0));
            } else {
                mode = 1;
            }
        }
        if chosen_c.is_none() && mode == 1 {
            let sub: Vec<u32> = base.iter().copied().filter(|&i| cache.pos_bucket[i as usize] == pbuk).collect();
            if sub.len() >= 8 {
                chosen_c = Some((sub, 1));
            }
        }
        if chosen_c.is_none() && mode == 3 && !sl_set.is_empty() {
            // Shortlist cohort should include shortlisted peers even if they played < 270 mins
            let mut sub: Vec<u32> = if p1.has_ms {
                (0..cache.m as u32)
                    .filter(|&i| sl_set.contains(&cache.uids[i as usize]) && mins_col[i as usize] > 0.0)
                    .collect()
            } else {
                Vec::new()
            };
            if sub.is_empty() {
                sub = (0..cache.m as u32)
                    .filter(|&i| sl_set.contains(&cache.uids[i as usize]))
                    .collect();
            }
            if !sub.is_empty() {
                chosen_c = Some((sub, 3));
            }
        }
        chosen_c.unwrap_or((base, 2))
    };
    let cohort_n = cohort.len();

    // Collect unique stat IDs needed (radar + bench + value_num=79)
    let mut uniq_ids: Vec<u8> = Vec::with_capacity(radar_ids.len() + bench_ids.len() + 1);
    let mut seen_s = [false; N_METRICS];
    for &id in radar_ids.iter().chain(bench_ids.iter()).chain(std::iter::once(&79u8)) {
        if (id as usize) < N_METRICS && !seen_s[id as usize] {
            seen_s[id as usize] = true;
            uniq_ids.push(id);
        }
    }

    struct CohortStat {
        sid: u8,
        n: usize,
        min: f32,
        max: f32,
        p02: f32,
        p98: f32,
        mean: f32,
        p1_pct: f32,
        p2_pct: f32,
        avg_pct: f32,
    }
    let cohort_ref = &cohort;
    let p1_m = &p1.metrics;
    let p2_m = p2.as_ref().map(|x| &x.metrics);
    let p1_in_c = cache.uid_to_pos.get(&p1.uid).map(|&pos| cohort.contains(&pos)).unwrap_or(false);
    let p2_same = p2.as_ref().map(|x| x.uid == p1.uid).unwrap_or(false);
    let p2_in_c = p2_same || p2.as_ref().and_then(|x| cache.uid_to_pos.get(&x.uid)).map(|&pos| cohort.contains(&pos)).unwrap_or(false);

    let mut cstats: HashMap<u8, CohortStat> = HashMap::with_capacity(uniq_ids.len());
    if !uniq_ids.is_empty() {
        let uniq_ref = &uniq_ids;
        let n_threads = std::thread::available_parallelism()
            .map(|p| p.get())
            .unwrap_or(4)
            .min(8)
            .min(uniq_ids.len());
        let mut chunks: Vec<Vec<CohortStat>> = Vec::with_capacity(n_threads);
        std::thread::scope(|s| {
            let mut hs = Vec::with_capacity(n_threads);
            for wid in 0..n_threads {
                hs.push(s.spawn(move || {
                    let mut loc = Vec::new();
                    let mut idx = wid;
                    while idx < uniq_ref.len() {
                        let sid = uniq_ref[idx];
                        let col = &cache.metrics[sid as usize];
                        let hib = HIGHER_IS_BETTER[sid as usize];
                        let mut vals: Vec<f32> = Vec::with_capacity(cohort_ref.len() + 2);
                        for &ci in cohort_ref {
                            let v = col[ci as usize];
                            if v.is_finite() { vals.push(v); }
                        }
                        if !p1_in_c && p1_m[sid as usize].is_finite() { vals.push(p1_m[sid as usize]); }
                        if let Some(m2) = p2_m {
                            if !p2_in_c && m2[sid as usize].is_finite() { vals.push(m2[sid as usize]); }
                        }
                        let nv = vals.len();
                        let cs = if nv == 0 {
                            CohortStat {
                                sid, n: 0, min: f32::NAN, max: f32::NAN, p02: f32::NAN, p98: f32::NAN, mean: f32::NAN,
                                p1_pct: f32::NAN, p2_pct: f32::NAN, avg_pct: f32::NAN,
                            }
                        } else {
                            vals.sort_unstable_by(|a, b| a.total_cmp(b));
                            let sum: f64 = vals.iter().map(|&x| x as f64).sum();
                            let mean = (sum / nv as f64) as f32;
                            let i02 = (((nv - 1) as f32) * 0.02) as usize;
                            let i98 = (((nv - 1) as f32) * 0.98) as usize;
                            let v1 = p1_m[sid as usize];
                            let p1_pct = if v1.is_finite() { pct_in_sorted(&vals, v1, hib) } else { f32::NAN };
                            let p2_pct = if let Some(m2) = p2_m {
                                let v2 = m2[sid as usize];
                                if v2.is_finite() { pct_in_sorted(&vals, v2, hib) } else { f32::NAN }
                            } else { f32::NAN };
                            let avg_pct = pct_in_sorted(&vals, mean, hib);
                            CohortStat {
                                sid, n: nv, min: vals[0], max: vals[nv - 1],
                                p02: vals[i02], p98: vals[i98], mean, p1_pct, p2_pct, avg_pct,
                            }
                        };
                        loc.push(cs);
                        idx += n_threads;
                    }
                    loc
                }));
            }
            for h in hs {
                chunks.push(h.join().unwrap());
            }
        });
        for chunk in chunks {
            for cs in chunk {
                cstats.insert(cs.sid, cs);
            }
        }
    }

    // Composite benchmark percentiles (NaN when player has 0 valid benchmark metrics)
    let calc_bench = |is_p2: bool| -> f32 {
        let m_arr = if is_p2 {
            match p2_m { Some(x) => x, None => return f32::NAN }
        } else { p1_m };
        let mut sum = 0.0f32;
        let mut cnt = 0usize;
        for &bid in bench_ids {
            if (bid as usize) >= N_METRICS {
                continue;
            }
            if let Some(cs) = cstats.get(&bid) {
                let p = if is_p2 { cs.p2_pct } else { cs.p1_pct };
                if cs.n > 0 && m_arr[bid as usize].is_finite() && p.is_finite() {
                    sum += p;
                    cnt += 1;
                }
            }
        }
        if cnt > 0 { sum / cnt as f32 } else { f32::NAN }
    };
    let p1_bench_pct = calc_bench(false);
    let p2_bench_pct = calc_bench(true);
    let p1_val_pct = cstats.get(&79u8).map(|cs| if cs.n > 1 && cs.p1_pct.is_finite() { cs.p1_pct } else { f32::NAN }).unwrap_or(f32::NAN);

    // Pack binary response:
    // ok:u8(1), has_p2:u8, resolved_mode:u8, pad:u8, cohort_n:u32,
    // p1_bench_pct:f32, p2_bench_pct:f32, p1_val_pct:f32,
    // write_player(p1), if has_p2: write_player(p2),
    // n_radar:u16, then per radar axis (10*f32 = 40 bytes):
    //   p1_mm, p1_pct_norm, p1_pct, p2_mm, p2_pct_norm, p2_pct, avg_mm, avg_pct_norm, avg_raw, best_raw
    let mut out = Vec::with_capacity(2048);
    out.push(1);
    out.push(if p2.is_some() { 1 } else { 0 });
    out.push(resolved_mode);
    out.push(0);
    out.extend_from_slice(&(cohort_n as u32).to_le_bytes());
    out.extend_from_slice(&p1_bench_pct.to_le_bytes());
    out.extend_from_slice(&p2_bench_pct.to_le_bytes());
    out.extend_from_slice(&p1_val_pct.to_le_bytes());

    let write_p = |dst: &mut Vec<u8>, p: &PlayerFullData| {
        dst.extend_from_slice(&p.uid.to_le_bytes());
        dst.push(p.age);
        dst.push(p.primary_pos);
        dst.push(p.pos_bucket);
        dst.push((if p.is_gk { 1 } else { 0 }) | (if p.has_ms { 2 } else { 0 }));
        dst.extend_from_slice(&p.pos_mask.to_le_bytes());
        let nl = p.name.len().min(u16::MAX as usize);
        let cl = p.club.len().min(u16::MAX as usize);
        dst.extend_from_slice(&(nl as u16).to_le_bytes());
        dst.extend_from_slice(&p.name[..nl]);
        dst.extend_from_slice(&(cl as u16).to_le_bytes());
        dst.extend_from_slice(&p.club[..cl]);
        for &v in &p.metrics {
            dst.extend_from_slice(&v.to_le_bytes());
        }
    };
    write_p(&mut out, &p1);
    if let Some(ref p2d) = p2 {
        write_p(&mut out, p2d);
    }

    out.extend_from_slice(&(radar_ids.len() as u16).to_le_bytes());
    for &rid in radar_ids {
        let valid_rid = (rid as usize) < N_METRICS;
        let hib = if valid_rid { HIGHER_IS_BETTER[rid as usize] } else { true };
        let cs = if valid_rid { cstats.get(&rid) } else { None };
        let (has_cohort, s_lo, s_hi, vmean, vbest, p1_pct, p2_pct, avg_pct) = match cs {
            Some(c) if c.n > 0 => {
                let mut lo = if c.n >= 20 { c.p02 } else { c.min };
                let mut hi = if c.n >= 20 { c.p98 } else { c.max };
                if (hi - lo).abs() < 1e-6 { lo = c.min; hi = c.max; }
                let vb = if hib { c.max } else { c.min };
                (true, lo, hi, c.mean, vb, c.p1_pct, c.p2_pct, c.avg_pct)
            }
            _ => (false, 0.0, 1.0, f32::NAN, f32::NAN, f32::NAN, f32::NAN, f32::NAN),
        };
        let v1 = p1.metrics.get(rid as usize).copied().unwrap_or(f32::NAN);
        let p1_mm = if has_cohort && v1.is_finite() {
            minmax_norm_f32(s_lo, s_hi, v1, hib)
        } else {
            f32::NAN
        };
        let avg_mm = if has_cohort && vmean.is_finite() {
            minmax_norm_f32(s_lo, s_hi, vmean, hib)
        } else {
            f32::NAN
        };
        let p2_mm = if let Some(ref p2d) = p2 {
            let v2 = p2d.metrics.get(rid as usize).copied().unwrap_or(f32::NAN);
            if has_cohort && v2.is_finite() {
                minmax_norm_f32(s_lo, s_hi, v2, hib)
            } else {
                f32::NAN
            }
        } else {
            f32::NAN
        };
        for v in [
            p1_mm, p1_pct * 0.01, p1_pct,
            p2_mm, p2_pct * 0.01, p2_pct,
            avg_mm, avg_pct * 0.01, vmean, vbest,
        ] {
            out.extend_from_slice(&v.to_le_bytes());
        }
    }
    out
}

/// Fast Rust compare-player picker search across the stats cache (with diacritic folding).
pub fn search_compare_packed(
    cache: &StatsSoaCache,
    query_utf8: &[u8],
    prefer_bucket: u8,
    sl_uids: &[u32],
    exclude_uid: u32,
    limit: usize,
) -> Vec<u8> {
    let sl_set: HashSet<u32> = sl_uids.iter().copied().collect();
    let mut q_fold = Vec::new();
    let q_trim = String::from_utf8_lossy(query_utf8).trim().as_bytes().to_vec();
    if !q_trim.is_empty() {
        fold_ascii_diacritic(&q_trim, &mut q_fold);
    }

    let hide_ability = (prefer_bucket & 0x80) != 0;
    let pref_b = prefer_bucket & 0x7F;
    let mut cands: Vec<(u32, i64)> = Vec::with_capacity(256);
    let mins_col = &cache.metrics[0];
    let avgr_col = &cache.metrics[4];
    let pca_col = &cache.metrics[72];
    let ca_col = &cache.metrics[73];
    for i in 0..cache.m {
        let u = cache.uids[i];
        if u == exclude_uid { continue; }
        let hay = &cache.folded_arena[cache.folded_offs[i] as usize..cache.folded_offs[i + 1] as usize];
        let mut score: i64 = 0;
        if !q_fold.is_empty() {
            if !contains_subslice(hay, &q_fold) { continue; }
            if hay.starts_with(&q_fold) { score += 1_000_000; }
        } else {
            if sl_set.contains(&u) { score += 4_000_000; }
            if cache.pos_bucket[i] == pref_b { score += 1_000_000; }
        }
        if mins_col[i] >= 90.0 { score += 200_000; }
        if hide_ability {
            if avgr_col[i].is_finite() { score += (avgr_col[i] * 100.0) as i64; }
            if mins_col[i].is_finite() { score += (mins_col[i] as i64).min(5000); }
        } else {
            let pca = if pca_col[i].is_finite() { pca_col[i] } else { ca_col[i] };
            if pca.is_finite() { score += (pca * 100.0) as i64; }
        }
        cands.push((i as u32, score));
    }
    let val_col = &cache.metrics[79];
    let cmp_cands = |a: &(u32, i64), b: &(u32, i64)| -> std::cmp::Ordering {
        b.1.cmp(&a.1)
            .then_with(|| {
                let va = val_col[a.0 as usize];
                let vb = val_col[b.0 as usize];
                let fa = if va.is_finite() { va } else { f32::NEG_INFINITY };
                let fb = if vb.is_finite() { vb } else { f32::NEG_INFINITY };
                fb.total_cmp(&fa)
            })
            .then_with(|| cache.folded_name_slice(a.0 as usize).cmp(cache.folded_name_slice(b.0 as usize)))
    };
    let lim = limit.clamp(1, 100).min(cands.len());
    if lim > 0 && lim < cands.len() {
        cands.select_nth_unstable_by(lim - 1, cmp_cands);
        cands.truncate(lim);
    }
    cands.sort_unstable_by(cmp_cands);

    let mut out = Vec::with_capacity(4 + lim * 48);
    out.extend_from_slice(&(lim as u32).to_le_bytes());
    for (mi, _) in cands {
        let i = mi as usize;
        let nm = cache.name_slice(i);
        let cl = cache.club_slice(i);
        out.extend_from_slice(&cache.uids[i].to_le_bytes());
        out.push(cache.ages[i]);
        out.push(if sl_set.contains(&cache.uids[i]) { 1 } else { 0 });
        out.extend_from_slice(&cache.pos_masks[i].to_le_bytes());
        let mins = if mins_col[i].is_finite() { mins_col[i] as u32 } else { 0 };
        out.extend_from_slice(&mins.to_le_bytes());
        out.extend_from_slice(&cache.metrics[4][i].to_le_bytes()); // avg_rating
        let nl = nm.len().min(u16::MAX as usize);
        let cl_len = cl.len().min(u16::MAX as usize);
        out.extend_from_slice(&(nl as u16).to_le_bytes());
        out.extend_from_slice(&nm[..nl]);
        out.extend_from_slice(&(cl_len as u16).to_le_bytes());
        out.extend_from_slice(&cl[..cl_len]);
    }
    out
}
