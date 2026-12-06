// Parallel Rust FM27 Club Manager Scanner & Zero-Dict Club Analytics Engine
// (KOLMOGOROV_OMEGA + HYPER_PARALLELIZATION_CORE: zero external deps, zero idle RAM cache, GIL-free FFI)

use std::collections::HashMap;
use std::sync::Arc;

use crate::stats::fold_ascii_diacritic;
use crate::store::{
    split_nul, FmStore, DEV_NONE, FLAG_AVGR_NONE, FLAG_GENDER_SHIFT, FLAG_IS_FREE, INT32_NONE,
    INT64_NONE, SCORE_NONE,
};

const MISSING_U32: u32 = 0xFFFF_FFFF;
const EARLIEST_GAME_YEAR: u16 = 1900;
const DAY_OF_YEAR_MASK: u16 = 0x01FF;
const TIME_SLOT_SHIFT: u32 = 9;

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
    let limit = hay.len() - nl;
    let mut i = 0usize;
    while i <= limit {
        if hay[i] == first && &hay[i..i + nl] == needle {
            return true;
        }
        i += 1;
    }
    false
}

#[inline]
fn r_u16(b: &[u8], o: usize) -> u16 {
    u16::from_le_bytes([b[o], b[o + 1]])
}

#[inline]
fn r_i16(b: &[u8], o: usize) -> i16 {
    i16::from_le_bytes([b[o], b[o + 1]])
}

#[inline]
fn r_u32(b: &[u8], o: usize) -> u32 {
    u32::from_le_bytes([b[o], b[o + 1], b[o + 2], b[o + 3]])
}

#[inline]
fn r_i32(b: &[u8], o: usize) -> i32 {
    i32::from_le_bytes([b[o], b[o + 1], b[o + 2], b[o + 3]])
}

#[inline]
fn r_i64(b: &[u8], o: usize) -> i64 {
    i64::from_le_bytes([
        b[o],
        b[o + 1],
        b[o + 2],
        b[o + 3],
        b[o + 4],
        b[o + 5],
        b[o + 6],
        b[o + 7],
    ])
}

// ============================================================================
// 1. Parallel Rust Head-Manager Scanner on raw game_db (~30-60 ms vs 8.3 s Py)
// ============================================================================

struct MgrScanLayout {
    tag: Vec<u8>,
    selector_off: usize,
    team_id_off: usize,
    wage_off: usize,
    job_off_from_sel: usize,
    offer_off_from_sel: Option<usize>,
    uid_off: usize,
    uid_copy_off: usize,
    kind_off: usize,
    staff_kind: u8,
    target_job: u8,
    alloc_uid_min: u32,
    entry_count_off: usize,
    entry_bytes: usize,
    ability_base_off: usize,
    cur_ability_off: usize,
    pot_ability_off: usize,
    sentinel_off: usize,
    sentinel_val: u8,
    header_search_bytes: usize,
    pblock_after_tag: usize,
    pblock_search_bytes: usize,
    pers_off_from_birth: usize,
    pers_count: usize,
    pers_min: u8,
    pers_max: u8,
    date_zero_off: usize,
    date_zero_count: usize,
    nation_off: usize,
    legal_name_off: usize,
    trait_bits_off: isize,
    legal_name_min: usize,
    legal_name_max: usize,
    name_id_limit: u32,
    selector_max: u32,
    team_max: u32,
    clock_year: u16,
}

impl MgrScanLayout {
    fn parse(blob: &[u8]) -> Option<Self> {
        const FIXED_BYTES: usize = 95;
        if blob.len() < 2 + FIXED_BYTES {
            return None;
        }
        let mut o = 0usize;
        let tlen = blob[o] as usize;
        o += 1;
        if tlen == 0
            || tlen > 16
            || o.checked_add(tlen)
                .and_then(|x| x.checked_add(FIXED_BYTES))
                .map_or(true, |end| end > blob.len())
        {
            return None;
        }
        let tag = blob[o..o + tlen].to_vec();
        o += tlen;
        let ri32 = |pos: &mut usize| -> i32 {
            let v = r_i32(blob, *pos);
            *pos += 4;
            v
        };
        let ru32 = |pos: &mut usize| -> u32 {
            let v = r_u32(blob, *pos);
            *pos += 4;
            v
        };
        let ru16 = |pos: &mut usize| -> u16 {
            let v = r_u16(blob, *pos);
            *pos += 2;
            v
        };
        let ri16 = |pos: &mut usize| -> i16 {
            let v = r_i16(blob, *pos);
            *pos += 2;
            v
        };
        let ru8 = |pos: &mut usize| -> u8 {
            let v = blob[*pos];
            *pos += 1;
            v
        };

        let req_usize = |v: i32| -> Option<usize> {
            if v < 0 { None } else { Some(v as usize) }
        };
        let selector_off = req_usize(ri32(&mut o))?;
        let team_id_off = req_usize(ri32(&mut o))?;
        let wage_off = req_usize(ri32(&mut o))?;
        let job_off_from_sel = req_usize(ri32(&mut o))?;
        let offer_raw = ri32(&mut o);
        let offer_off_from_sel = if offer_raw >= 0 {
            Some(offer_raw as usize)
        } else {
            None
        };
        let uid_off = req_usize(ri32(&mut o))?;
        let uid_copy_off = req_usize(ri32(&mut o))?;
        let kind_off = req_usize(ri32(&mut o))?;
        let staff_kind = ru8(&mut o);
        let target_job = ru8(&mut o);
        let alloc_uid_min = ru32(&mut o);
        let entry_count_off = ru16(&mut o) as usize;
        let entry_bytes = ru16(&mut o) as usize;
        let ability_base_off = ru16(&mut o) as usize;
        let cur_ability_off = ru16(&mut o) as usize;
        let pot_ability_off = ru16(&mut o) as usize;
        let sentinel_off = ru16(&mut o) as usize;
        let sentinel_val = ru8(&mut o);
        let header_search_bytes = ru32(&mut o) as usize;
        let pblock_after_tag = ru32(&mut o) as usize;
        let pblock_search_bytes = ru32(&mut o) as usize;
        let pers_off_from_birth = ru16(&mut o) as usize;
        let pers_count = ru8(&mut o) as usize;
        let pers_min = ru8(&mut o);
        let pers_max = ru8(&mut o);
        let date_zero_off = ru16(&mut o) as usize;
        let date_zero_count = ru8(&mut o) as usize;
        let nation_off = ru16(&mut o) as usize;
        let legal_name_off = ru16(&mut o) as usize;
        let trait_bits_off = ri16(&mut o) as isize;
        let legal_name_min = ru16(&mut o) as usize;
        let legal_name_max = ru16(&mut o) as usize;
        let name_id_limit = ru32(&mut o);
        let selector_max = ru32(&mut o);
        let team_max = ru32(&mut o);
        let clock_year = ru16(&mut o);

        if pers_off_from_birth == 0 || pers_count == 0 {
            return None;
        }
        Some(Self {
            tag,
            selector_off,
            team_id_off,
            wage_off,
            job_off_from_sel,
            offer_off_from_sel,
            uid_off,
            uid_copy_off,
            kind_off,
            staff_kind,
            target_job,
            alloc_uid_min,
            entry_count_off,
            entry_bytes,
            ability_base_off,
            cur_ability_off,
            pot_ability_off,
            sentinel_off,
            sentinel_val,
            header_search_bytes,
            pblock_after_tag,
            pblock_search_bytes,
            pers_off_from_birth,
            pers_count,
            pers_min,
            pers_max,
            date_zero_off,
            date_zero_count,
            nation_off,
            legal_name_off,
            trait_bits_off,
            legal_name_min,
            legal_name_max,
            name_id_limit,
            selector_max,
            team_max,
            clock_year,
        })
    }
}

#[derive(Clone)]
struct ScannedMgr {
    club_uid: u32,
    team_slot: u8,
    tag_off: usize,
    ca: i16,
    pa: i16,
    nation_id: i32,
    birth_year: u16,
    birth_doy: u16,
    wage: u32,
    first_id: u32,
    surname_id: u32,
    common_id: u32,
    legal_name: Vec<u8>,
}

#[inline]
fn in_closed_club_span(spans: &[u32], off: usize) -> bool {
    let n_pairs = spans.len() / 2;
    if n_pairs == 0 {
        return false;
    }
    let Ok(off_u) = u32::try_from(off) else {
        return false;
    };
    let mut lo = 0usize;
    let mut hi = n_pairs;
    while lo < hi {
        let mid = (lo + hi) / 2;
        let end = spans[mid * 2 + 1];
        if end <= off_u {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    if lo < n_pairs {
        let start = spans[lo * 2];
        let end = spans[lo * 2 + 1];
        return off_u >= start && off_u < end;
    }
    false
}

#[inline]
fn read_staff_ability(db: &[u8], header: usize, lay: &MgrScanLayout) -> Option<(i16, i16)> {
    let ec_off = header + lay.entry_count_off;
    if ec_off >= db.len() {
        return None;
    }
    let ec = db[ec_off] as usize;
    let ab = header + lay.ability_base_off + lay.entry_bytes * ec;
    let need = ab + lay.sentinel_off.max(lay.pot_ability_off + 2).max(lay.cur_ability_off + 2) + 1;
    if need > db.len() {
        return None;
    }
    let ca = r_u16(db, ab + lay.cur_ability_off);
    let pa = r_i16(db, ab + lay.pot_ability_off);
    let sent = db[ab + lay.sentinel_off];
    if (1..=200).contains(&ca) && (1..=200).contains(&pa) && sent == lay.sentinel_val {
        Some((ca as i16, pa))
    } else {
        None
    }
}

fn locate_staff_header(
    db: &[u8],
    person_id: u32,
    tag_off: usize,
    lay: &MgrScanLayout,
) -> Option<(usize, i16, i16)> {
    let start = tag_off.saturating_sub(lay.header_search_bytes);
    let needle = person_id.to_le_bytes();
    let max_ext = lay.kind_off.max(lay.uid_copy_off + 4).max(lay.uid_off + 4) + 1;
    if tag_off < start + 4 {
        return None;
    }
    let mut pos = tag_off - 4;
    loop {
        if db[pos..pos + 4] == needle && pos + max_ext <= db.len() {
            let uid = r_u32(db, pos + lay.uid_off);
            let uid2 = r_u32(db, pos + lay.uid_copy_off);
            let kind = db[pos + lay.kind_off];
            if kind == lay.staff_kind
                && uid != 0
                && uid != MISSING_U32
                && uid2 != 0
                && uid2 != MISSING_U32
            {
                if uid == uid2 {
                    let (ca, pa) = read_staff_ability(db, pos, lay).unwrap_or((-1, -1));
                    return Some((pos, ca, pa));
                } else if uid >= lay.alloc_uid_min {
                    if let Some((ca, pa)) = read_staff_ability(db, pos, lay) {
                        return Some((pos, ca, pa));
                    }
                }
            }
        }
        if pos == start {
            break;
        }
        pos -= 1;
    }
    None
}

struct DecodedPersonBasic {
    first_id: u32,
    surname_id: u32,
    common_id: u32,
    nation_id: i32,
    birth_year: u16,
    birth_doy: u16,
    legal_name: Vec<u8>,
}

fn decode_person_basic(
    db: &[u8],
    tag_off: usize,
    lay: &MgrScanLayout,
) -> Option<DecodedPersonBasic> {
    let w_start = tag_off.saturating_add(lay.pblock_after_tag);
    let w_end = tag_off.saturating_add(lay.pblock_search_bytes).min(db.len());
    let zero_from_birth = lay.pers_off_from_birth - 1;
    let s_start = w_start.saturating_add(zero_from_birth);
    let run_len = 1usize.saturating_add(lay.pers_count);
    if s_start.saturating_add(run_len) > w_end {
        return None;
    }

    let mut i = s_start;
    let limit = w_end - run_len;
    while i <= limit {
        if db[i] != 0 {
            i += 1;
            continue;
        }
        let mut ok_run = true;
        for k in 1..=lay.pers_count {
            let b = db[i + k];
            if b < lay.pers_min || b > lay.pers_max {
                ok_run = false;
                break;
            }
        }
        if !ok_run {
            i += 1;
            continue;
        }
        let birth_off = i - zero_from_birth;
        if birth_off < 4
            || birth_off.saturating_add(4) > w_end
            || birth_off
                .saturating_add(lay.date_zero_off)
                .saturating_add(lay.date_zero_count)
                > w_end
        {
            i += 1;
            continue;
        }
        let raw_bw = r_u32(db, birth_off);
        let packed = (raw_bw & 0xFFFF) as u16;
        let year = (raw_bw >> 16) as u16;
        let doy = packed & DAY_OF_YEAR_MASK;
        if (packed >> TIME_SLOT_SHIFT) != 0
            || doy == 0
            || doy > 366
            || year < EARLIEST_GAME_YEAR
            || year > lay.clock_year
        {
            i += 1;
            continue;
        }
        let dz_off = birth_off.saturating_add(lay.date_zero_off);
        let mut zeros_ok = true;
        for k in 0..lay.date_zero_count {
            if db[dz_off + k] != 0 {
                zeros_ok = false;
                break;
            }
        }
        if !zeros_ok {
            i += 1;
            continue;
        }

        // Legal name length check (0 fast path, else scan backwards)
        let mut legal_len: Option<usize> = None;
        if r_u32(db, birth_off - 4) == 0 {
            legal_len = Some(0);
        } else {
            for cand_len in lay.legal_name_min..=lay.legal_name_max {
                if birth_off < 4 + cand_len {
                    break;
                }
                let len_at = birth_off - 4 - cand_len;
                if r_u32(db, len_at) as usize == cand_len {
                    let slice_nm = &db[len_at + 4..birth_off];
                    if !slice_nm.contains(&0) && std::str::from_utf8(slice_nm).is_ok() {
                        legal_len = Some(cand_len);
                        break;
                    }
                }
            }
        }
        let Some(llen) = legal_len else {
            i += 1;
            continue;
        };
        let block_start = match birth_off.checked_sub(lay.legal_name_off.saturating_add(llen)) {
            Some(v) => v,
            None => {
                i += 1;
                continue;
            }
        };
        let nb_off_i = block_start as isize + lay.trait_bits_off;
        if nb_off_i < 0 {
            i += 1;
            continue;
        }
        let nb_off = nb_off_i as usize;
        if nb_off.saturating_add(23) > db.len() {
            i += 1;
            continue;
        }
        let first_id = r_u32(db, nb_off + 8);
        let z1 = db[nb_off + 12];
        let surname_id = r_u32(db, nb_off + 13);
        let z2 = db[nb_off + 17];
        let common_id = r_u32(db, nb_off + 18);
        let z3 = db[nb_off + 22];
        if z1 != 0 || z2 != 0 || z3 != 0 {
            i += 1;
            continue;
        }
        if (first_id != MISSING_U32 && first_id >= lay.name_id_limit)
            || (surname_id != MISSING_U32 && surname_id >= lay.name_id_limit)
            || (common_id != MISSING_U32 && common_id >= lay.name_id_limit)
        {
            i += 1;
            continue;
        }
        let nation_id = if birth_off.saturating_add(lay.nation_off).saturating_add(2) <= db.len() {
            r_u16(db, birth_off + lay.nation_off) as i32
        } else {
            -1
        };
        let legal_name = if llen > 0 {
            db[block_start + lay.legal_name_off..block_start + lay.legal_name_off + llen].to_vec()
        } else {
            Vec::new()
        };
        return Some(DecodedPersonBasic {
            first_id,
            surname_id,
            common_id,
            nation_id,
            birth_year: year,
            birth_doy: doy,
            legal_name,
        });
    }
    None
}

pub fn scan_club_managers(
    game_db: &[u8],
    team_ids: &[u32],
    team_club_uids: &[u32],
    team_slots: &[u8],
    closed_club_spans: &[u32],
    sorted_player_pidxs: &[u32],
    layout_blob: &[u8],
) -> Vec<u8> {
    let Some(lay) = MgrScanLayout::parse(layout_blob) else {
        return Vec::new();
    };
    let n_teams = team_ids.len().min(team_club_uids.len()).min(team_slots.len());
    let mut team_map: HashMap<u32, (u32, u8)> = HashMap::with_capacity(n_teams);
    for k in 0..n_teams {
        team_map.insert(team_ids[k], (team_club_uids[k], team_slots[k]));
    }
    let tag = &lay.tag;
    let tlen = tag.len();
    let min_record_tail = tlen
        .max(lay.wage_off.saturating_add(4))
        .max(lay.selector_off.saturating_add(4))
        .max(
            lay.selector_off
                .saturating_add(lay.job_off_from_sel)
                .saturating_add(1),
        )
        .max(lay.team_id_off.saturating_add(4))
        .max(
            lay.offer_off_from_sel
                .map(|oo| lay.selector_off.saturating_add(oo).saturating_add(tlen))
                .unwrap_or(0),
        );

    if game_db.len() <= min_record_tail {
        return Vec::new();
    }
    let scan_end = game_db.len() - min_record_tail;
    let n_threads = std::thread::available_parallelism()
        .map(|p| p.get())
        .unwrap_or(4)
        .min(8);
    let csz = (scan_end + n_threads - 1) / n_threads;

    let team_map_ref = &team_map;
    let lay_ref = &lay;
    let mut per_thread: Vec<Vec<ScannedMgr>> = Vec::with_capacity(n_threads);
    std::thread::scope(|s| {
        let mut hs = Vec::with_capacity(n_threads);
        let mut st = 0usize;
        while st < scan_end {
            let en = (st + csz).min(scan_end);
            hs.push(s.spawn(move || {
                let mut found: Vec<ScannedMgr> = Vec::new();
                let t0 = tag[0];
                let mut pos = st;
                while pos < en {
                    if game_db[pos] != t0 || &game_db[pos..pos + tlen] != tag.as_slice() {
                        pos += 1;
                        continue;
                    }
                    // Fast 1-byte job_code pre-filter (eliminates >98% of hits immediately!)
                    let job_b = game_db[pos + lay_ref.selector_off + lay_ref.job_off_from_sel];
                    if job_b != lay_ref.target_job {
                        pos += 1;
                        continue;
                    }
                    if let Some(oo) = lay_ref.offer_off_from_sel {
                        let o_at = pos + lay_ref.selector_off + oo;
                        if &game_db[o_at..o_at + tlen] == tag.as_slice() {
                            pos += 1;
                            continue;
                        }
                    }
                    let sel = r_u32(game_db, pos + lay_ref.selector_off);
                    let tid = r_u32(game_db, pos + lay_ref.team_id_off);
                    if sel == 0 || sel > lay_ref.selector_max || tid == 0 || tid > lay_ref.team_max {
                        pos += 1;
                        continue;
                    }
                    let Some(&(club_uid, team_slot)) = team_map_ref.get(&tid) else {
                        pos += 1;
                        continue;
                    };
                    // Senior first-team head managers only (never promote U18/U21/B-team coaches to senior Head Manager!)
                    if team_slot != 0 {
                        pos += 1;
                        continue;
                    }
                    if in_closed_club_span(closed_club_spans, pos) {
                        pos += 1;
                        continue;
                    }
                    let person_id = sel - 1;
                    if sorted_player_pidxs.binary_search(&person_id).is_ok() {
                        pos += 1;
                        continue;
                    }
                    let Some((_hdr, ca, pa)) = locate_staff_header(game_db, person_id, pos, lay_ref)
                    else {
                        pos += 1;
                        continue;
                    };
                    let Some(pb) = decode_person_basic(game_db, pos, lay_ref) else {
                        pos += 1;
                        continue;
                    };
                    let wage = r_u32(game_db, pos + lay_ref.wage_off);
                    found.push(ScannedMgr {
                        club_uid,
                        team_slot,
                        tag_off: pos,
                        ca,
                        pa,
                        nation_id: pb.nation_id,
                        birth_year: pb.birth_year,
                        birth_doy: pb.birth_doy,
                        wage,
                        first_id: pb.first_id,
                        surname_id: pb.surname_id,
                        common_id: pb.common_id,
                        legal_name: pb.legal_name,
                    });
                    pos += tlen;
                }
                found
            }));
            st = en;
        }
        for h in hs {
            per_thread.push(h.join().unwrap());
        }
    });

    // Merge best senior (team_slot == 0) head manager per club_uid
    let mut best_by_club: HashMap<u32, ScannedMgr> = HashMap::with_capacity(2048);
    for chunk in per_thread {
        for m in chunk {
            match best_by_club.get(&m.club_uid) {
                None => {
                    best_by_club.insert(m.club_uid, m);
                }
                Some(prev) => {
                    let prev_key = (prev.ca >= 0, prev.ca, prev.tag_off);
                    let cur_key = (m.ca >= 0, m.ca, m.tag_off);
                    if cur_key > prev_key {
                        best_by_club.insert(m.club_uid, m);
                    }
                }
            }
        }
    }

    let mut out = Vec::with_capacity(4 + best_by_club.len() * 38);
    out.extend_from_slice(&(best_by_club.len() as u32).to_le_bytes());
    for m in best_by_club.into_values() {
        out.extend_from_slice(&m.club_uid.to_le_bytes());
        out.push(m.team_slot);
        out.extend_from_slice(&m.ca.to_le_bytes());
        out.extend_from_slice(&m.pa.to_le_bytes());
        out.extend_from_slice(&m.nation_id.to_le_bytes());
        out.extend_from_slice(&m.birth_year.to_le_bytes());
        out.extend_from_slice(&m.birth_doy.to_le_bytes());
        out.extend_from_slice(&m.wage.to_le_bytes());
        out.extend_from_slice(&m.first_id.to_le_bytes());
        out.extend_from_slice(&m.surname_id.to_le_bytes());
        out.extend_from_slice(&m.common_id.to_le_bytes());
        let ln = m.legal_name.len().min(u16::MAX as usize);
        out.extend_from_slice(&(ln as u16).to_le_bytes());
        out.extend_from_slice(&m.legal_name[..ln]);
    }
    out
}

pub const CLUB_COLOR_NONE: u32 = 0xFF00_0000;

#[inline]
fn find_u32_le(hay: &[u8], val: u32, start: usize, end: usize) -> Option<usize> {
    let end = end.min(hay.len());
    if start + 4 > end {
        return None;
    }
    let pat = val.to_le_bytes();
    let b0 = pat[0];
    let mut i = start;
    let limit = end - 4;
    while i <= limit {
        if hay[i] == b0 && hay[i + 1] == pat[1] && hay[i + 2] == pat[2] && hay[i + 3] == pat[3] {
            return Some(i);
        }
        i += 1;
    }
    None
}

#[inline]
fn find_ff4(hay: &[u8], start: usize, end: usize) -> Option<usize> {
    let end = end.min(hay.len());
    if start + 4 > end {
        return None;
    }
    let mut i = start;
    let limit = end - 4;
    while i <= limit {
        if hay[i] == 0xFF && hay[i + 1] == 0xFF && hay[i + 2] == 0xFF && hay[i + 3] == 0xFF {
            return Some(i);
        }
        i += 1;
    }
    None
}

#[inline]
fn rfind_ff8(hay: &[u8], start: usize, end: usize) -> Option<usize> {
    let end = end.min(hay.len());
    if start + 8 > end {
        return None;
    }
    let mut i = end - 8;
    loop {
        if hay[i] == 0xFF
            && hay[i + 1] == 0xFF
            && hay[i + 2] == 0xFF
            && hay[i + 3] == 0xFF
            && hay[i + 4] == 0xFF
            && hay[i + 5] == 0xFF
            && hay[i + 6] == 0xFF
            && hay[i + 7] == 0xFF
        {
            return Some(i);
        }
        if i <= start {
            break;
        }
        i -= 1;
    }
    None
}

#[inline]
fn valid_fm_year(db: &[u8], off: usize) -> bool {
    let yr = r_u16(db, off + 2);
    (1900..=2150).contains(&yr)
}

#[inline]
fn is_club_color_rec(db: &[u8], pos: usize, idx: u32) -> bool {
    if pos + 200 > db.len() {
        return false;
    }
    if r_u32(db, pos) != idx {
        return false;
    }
    let cnt0 = r_u16(db, pos + 7) as usize;
    if cnt0 > 1024 {
        return false;
    }
    let base = pos + 9 + cnt0 * 4;
    if base + 95 > db.len() || db[base + 34] != 1 {
        return false;
    }
    if !(valid_fm_year(db, base + 10)
        && valid_fm_year(db, base + 14)
        && valid_fm_year(db, base + 22)
        && valid_fm_year(db, base + 30)
        && valid_fm_year(db, base + 35)
        && valid_fm_year(db, base + 47)
        && valid_fm_year(db, base + 55)
        && valid_fm_year(db, base + 61)
        && valid_fm_year(db, base + 66)
        && valid_fm_year(db, base + 70))
    {
        return false;
    }
    let hb = db[base + 74];
    (hb == 1 && r_u32(db, base + 75) == idx) || hb == 0
}

#[inline]
fn extract_one_club_color(db: &[u8], s0: usize, s1: usize) -> (u32, u32) {
    if s1 <= s0 + 168 || s1 > db.len() {
        return (CLUB_COLOR_NONE, CLUB_COLOR_NONE);
    }
    let mut p = s0 + 150;
    let search_lim = s1.saturating_sub(14);
    while p + 4 <= search_lim {
        let Some(ff) = find_ff4(db, p, search_lim) else {
            break;
        };
        if ff >= s0 + 2 {
            let yr = r_u16(db, ff - 2);
            if yr == 0 || (1700..=2150).contains(&yr) {
                if ff + 11 < s1 {
                    let strlen = r_u32(db, ff + 6) as usize;
                    if strlen <= 128 {
                        let koff = ff + 10 + strlen;
                        if koff + 1 < s1 {
                            let kcnt = db[koff] as usize;
                            let col_off = koff + 1 + kcnt * 27;
                            if col_off + 8 <= s1
                                && db[col_off] == 0xFF
                                && db[col_off + 4] == 0xFF
                                && (kcnt == 0 || (db[koff + 1] <= 12 && db[koff + 2] <= 12))
                            {
                                let bg = ((db[col_off + 1] as u32) << 16)
                                    | ((db[col_off + 2] as u32) << 8)
                                    | (db[col_off + 3] as u32);
                                let fg = ((db[col_off + 5] as u32) << 16)
                                    | ((db[col_off + 6] as u32) << 8)
                                    | (db[col_off + 7] as u32);
                                return (bg, fg);
                            }
                        }
                    }
                }
            }
        }
        p = ff + 1;
    }
    if s1 > s0 + 194 {
        if let Some(ff8) = rfind_ff8(db, s0 + 180, s1 - 14) {
            if ff8 + 22 <= s1 && db[ff8 + 14] == 0xFF && db[ff8 + 18] == 0xFF {
                let bg = ((db[ff8 + 15] as u32) << 16)
                    | ((db[ff8 + 16] as u32) << 8)
                    | (db[ff8 + 17] as u32);
                let fg = ((db[ff8 + 19] as u32) << 16)
                    | ((db[ff8 + 20] as u32) << 8)
                    | (db[ff8 + 21] as u32);
                return (bg, fg);
            }
        }
    }
    (CLUB_COLOR_NONE, CLUB_COLOR_NONE)
}

/// Parallel Rust FM27 24-bit club color table extractor (~6-12 ms for all 26,000+ clubs).
/// Returns flat bytes: `club_count` pairs of `(bg_rgb: u32, fg_rgb: u32)` indexed by `club_index`.
pub fn scan_club_colors(game_db: &[u8], club_count: u32) -> Vec<u8> {
    let n_total = club_count as usize;
    if n_total == 0 || n_total > 200_000 || game_db.len() < 4096 {
        return Vec::new();
    }
    let mut table_start: Option<usize> = None;
    let mut p_h = 0usize;
    while let Some(i) = find_u32_le(game_db, club_count, p_h, game_db.len()) {
        if is_club_color_rec(game_db, i + 4, 0) {
            table_start = Some(i + 4);
            break;
        }
        p_h = i + 1;
    }
    let Some(mut cur) = table_start else {
        return Vec::new();
    };

    let mut starts: Vec<(usize, usize)> = Vec::with_capacity(n_total);
    for idx in 0..n_total {
        let idx_u = idx as u32;
        if !is_club_color_rec(game_db, cur, idx_u) {
            let lim = game_db.len().saturating_sub(196).min(cur.saturating_add(400_000));
            let mut p_scan = cur;
            let mut found = None;
            while let Some(i) = find_u32_le(game_db, idx_u, p_scan, lim) {
                if is_club_color_rec(game_db, i, idx_u) {
                    found = Some(i);
                    break;
                }
                p_scan = i + 1;
            }
            let Some(fpos) = found else {
                continue;
            };
            cur = fpos;
        }
        starts.push((idx, cur));
        cur = cur.saturating_add(169);
    }

    let n_found = starts.len();
    if n_found == 0 {
        return Vec::new();
    }
    let mut pairs: Vec<(u32, u32)> = vec![(CLUB_COLOR_NONE, CLUB_COLOR_NONE); n_total];
    let n_threads = std::thread::available_parallelism()
        .map(|v| v.get())
        .unwrap_or(4)
        .clamp(1, 8);
    let chunk_sz = (n_found + n_threads - 1) / n_threads;
    let starts_ref: &[(usize, usize)] = &starts;
    let mut extracted: Vec<(usize, (u32, u32))> = vec![(0, (CLUB_COLOR_NONE, CLUB_COLOR_NONE)); n_found];

    std::thread::scope(|s| {
        let mut base = 0usize;
        for out_chunk in extracted.chunks_mut(chunk_sz.max(1)) {
            let start_idx = base;
            base += out_chunk.len();
            s.spawn(move || {
                for (j, slot) in out_chunk.iter_mut().enumerate() {
                    let k = start_idx + j;
                    let (club_idx, s0) = starts_ref[k];
                    let s1 = if k + 1 < n_found {
                        starts_ref[k + 1].1
                    } else {
                        game_db.len().min(s0.saturating_add(8192))
                    };
                    *slot = (club_idx, extract_one_club_color(game_db, s0, s1));
                }
            });
        }
    });
    for (club_idx, col_pair) in extracted {
        if club_idx < n_total {
            pairs[club_idx] = col_pair;
        }
    }

    let mut out = Vec::with_capacity(n_total * 8);
    for (bg, fg) in pairs {
        out.extend_from_slice(&bg.to_le_bytes());
        out.extend_from_slice(&fg.to_le_bytes());
    }
    out
}

pub fn parse_club_colors_blob(raw: &[u8]) -> HashMap<i64, (u32, u32)> {
    let mut out = HashMap::new();
    if raw.len() < 4 {
        return out;
    }
    let n = r_u32(raw, 0) as usize;
    let max_n = (raw.len() - 4) / 16;
    let cnt = n.min(max_n);
    out.reserve(cnt);
    let mut o = 4usize;
    for _ in 0..cnt {
        let cuid = r_i64(raw, o);
        let bg = r_u32(raw, o + 8);
        let fg = r_u32(raw, o + 12);
        out.insert(cuid, (bg, fg));
        o += 16;
    }
    out
}

// ============================================================================
// 2. Compact Attached Club Metadata + Parallel Zero-Dict Clubs Analytics Cache
// ============================================================================

#[derive(Clone)]
pub struct ClubMetaEntry {
    pub club_uid: i64,
    pub reputation: i32,
    pub nation_id: i32,
    pub gender: i8,
    pub last_pos: i16,
    pub live_pos: i16,
    pub live_pts: i16,
    pub balance: i64,
    pub transfer_budget: i64,
    pub wage_budget_wk: i64,
    pub academy: u8,
    pub youth_rec: u8,
    pub mgr_ca: i16,
    pub mgr_age: u8,
    pub mgr_nation_id: i32,
    pub flags: u8, // bit0=managed_club, bit1=loaded_league, bit2=human_mgr
    pub bg_rgb: u32,
    pub fg_rgb: u32,
    pub name: String,
    pub short_name: String,
    pub nation_name: String,
    pub nation_key: String,
    pub league_name: String,
    pub manager_name: String,
}

pub struct ClubMetaBlock {
    pub entries: Vec<ClubMetaEntry>,
}

impl ClubMetaBlock {
    pub fn parse(blob: &[u8]) -> Result<Self, &'static str> {
        if blob.len() < 4 {
            return Err("clubs meta blob too short");
        }
        let n = r_u32(blob, 0) as usize;
        let mut o = 4usize;
        let mut entries = Vec::with_capacity(n.min(65536));
        let read_str = |pos: &mut usize| -> Result<String, &'static str> {
            if *pos + 2 > blob.len() {
                return Err("clubs meta truncated str len");
            }
            let l = r_u16(blob, *pos) as usize;
            *pos += 2;
            if *pos + l > blob.len() {
                return Err("clubs meta truncated str body");
            }
            let s = String::from_utf8_lossy(&blob[*pos..*pos + l]).into_owned();
            *pos += l;
            Ok(s)
        };
        for _ in 0..n {
            if o + 66 > blob.len() {
                return Err("clubs meta truncated record");
            }
            let club_uid = r_i64(blob, o);
            let reputation = r_i32(blob, o + 8);
            let nation_id = r_i32(blob, o + 12);
            let gender = blob[o + 16] as i8;
            let last_pos = r_i16(blob, o + 17);
            let live_pos = r_i16(blob, o + 19);
            let live_pts = r_i16(blob, o + 21);
            let balance = r_i64(blob, o + 23);
            let transfer_budget = r_i64(blob, o + 31);
            let wage_budget_wk = r_i64(blob, o + 39);
            let academy = blob[o + 47];
            let youth_rec = blob[o + 48];
            let mgr_ca = r_i16(blob, o + 49);
            let mgr_age = blob[o + 51];
            let mgr_nation_id = r_i32(blob, o + 52);
            let flags = blob[o + 56];
            // 1 pad byte at o+57
            let bg_rgb = r_u32(blob, o + 58);
            let fg_rgb = r_u32(blob, o + 62);
            o += 66;
            let name = read_str(&mut o)?;
            let short_name = read_str(&mut o)?;
            let nation_name = read_str(&mut o)?;
            let nation_key = read_str(&mut o)?;
            let league_name = read_str(&mut o)?;
            let manager_name = read_str(&mut o)?;
            entries.push(ClubMetaEntry {
                club_uid,
                reputation,
                nation_id,
                gender,
                last_pos,
                live_pos,
                live_pts,
                balance,
                transfer_budget,
                wage_budget_wk,
                academy,
                youth_rec,
                mgr_ca,
                mgr_age,
                mgr_nation_id,
                flags,
                bg_rgb,
                fg_rgb,
                name,
                short_name,
                nation_name,
                nation_key,
                league_name,
                manager_name,
            });
        }
        Ok(Self { entries })
    }
}

pub struct ClubRow {
    pub club_uid: i64,
    pub total_value: i64,
    pub avg_value: i64,
    pub total_wage_yr: i64,
    pub balance: i64,
    pub transfer_budget: i64,
    pub reputation: i32,
    pub nation_id: i32,
    pub mgr_nation_id: i32,
    pub squad_count: u32,
    pub total_goals: u32,
    pub top_player_uid: u32,
    pub avg_age: f32,
    pub avg_ca: f32,
    pub top11_ca: f32,
    pub avg_pa: f32,
    pub avg_proj_ca: f32,
    pub avg_ip: f32,
    pub avg_oop: f32,
    pub avg_rating: f32,
    pub display_pos: i16,
    pub live_pts: i16,
    pub mgr_ca: i16,
    pub wonderkids: u16,
    pub mgr_age: u8,
    pub academy: u8,
    pub youth_rec: u8,
    pub flags: u8,
    pub bg_rgb: u32,
    pub fg_rgb: u32,
    pub gender: i8,
    pub name: String,
    pub nation_name: String,
    pub nation_key: String,
    pub league_name: String,
    pub manager_name: String,
    pub top_player_name: String,
    pub folded_search: Vec<u8>,
    pub folded_name: Vec<u8>,
    pub folded_nation: Vec<u8>,
    pub folded_league: Vec<u8>,
    pub folded_manager: Vec<u8>,
    pub folded_top_player: Vec<u8>,
}

pub struct ClubsCache {
    pub rows: Vec<ClubRow>,
    pub loaded_count: u32,
}

#[derive(Default)]
struct ClubPlayerAgg {
    squad_count: u32,
    total_value: i64,
    val_count: u32,
    total_wage_wk: i64,
    age_sum: u32,
    age_cnt: u32,
    ca_vals: Vec<u16>,
    pa_sum: u64,
    pa_cnt: u32,
    pca_sum: f64,
    pca_cnt: u32,
    ip_sum: f64,
    ip_cnt: u32,
    oop_sum: f64,
    oop_cnt: u32,
    wonderkids: u16,
    avgr_sum: f64,
    avgr_cnt: u32,
    total_goals: u32,
    top_player_score: (i64, u32, u32), // (value_num, goals, uid) - 100% privacy-safe!
    top_player_idx: usize,
    has_top_player: bool,
    gender_men: u32,
    gender_women: u32,
    fallback_rep: i32,
    fallback_name: String,
}

impl ClubsCache {
    pub fn build(store: &FmStore, meta: Option<&ClubMetaBlock>) -> Arc<Self> {
        let n = store.count;
        // Parallel decode of all needed FmStore columns across threads
        let (
            (uids, ci, cu_dict, cn_raw, cr_dict),
            (vals, wwk, cas, pas, ages, flags),
            (dp_pca, bip, boop, goals, avgr, (nf_raw, nr_raw)),
        ) = std::thread::scope(|s| {
            let h1 = s.spawn(|| {
                (
                    store.dec_uids(),
                    store.dec_club_idxs(),
                    store.dec_club_uids(),
                    store.dec_dict("club_names"),
                    store.dec_club_reps(),
                )
            });
            let h2 = s.spawn(|| {
                let ca = store.dec_ca();
                let pa = store.dec_pa(Some(&ca), None);
                let val = store.dec_value_num(Some(&ca));
                let wk = store.dec_wage_wk_num(Some(&ca), None);
                let ag = store.dec_ages_bytes();
                let fl = store.dec_flags();
                (val, wk, ca, pa, ag, fl)
            });
            let h3 = s.spawn(|| {
                let pca = store.dec_derived_i16("proj_ca");
                let bip_s = store.dec_derived_i16("best_ip_score");
                let boop_s = store.dec_derived_i16("best_oop_score");
                let apps = store.dec_u16("apps");
                let gl = store.dec_goals_or_assists("goals", Some(&apps));
                let fl_local = store.dec_flags();
                let ar = store.dec_avg_rating(Some(&fl_local));
                let names = store.dec_names_pair();
                (pca, bip_s, boop_s, gl, ar, names)
            });
            (h1.join().unwrap(), h2.join().unwrap(), h3.join().unwrap())
        });

        let cn_sp = split_nul(&cn_raw);
        let nf_sp = split_nul(&nf_raw);
        let nr_sp = split_nul(&nr_raw);

        let mut agg_map: HashMap<i64, ClubPlayerAgg> = HashMap::with_capacity(store.club_count.max(512));
        for i in 0..n {
            let fl = flags[i];
            if (fl & FLAG_IS_FREE) != 0 {
                continue;
            }
            let c_idx = ci[i] as usize;
            let cuid = cu_dict.get(c_idx).copied().unwrap_or(INT64_NONE);
            if cuid == INT64_NONE || cuid < 0 {
                continue;
            }
            let entry = agg_map.entry(cuid).or_insert_with(|| {
                let cname = cn_sp
                    .get(c_idx)
                    .map(|b| String::from_utf8_lossy(b).into_owned())
                    .unwrap_or_default();
                let crep = cr_dict.get(c_idx).copied().unwrap_or(INT32_NONE);
                ClubPlayerAgg {
                    fallback_rep: if crep == INT32_NONE { -1 } else { crep },
                    fallback_name: cname,
                    ..Default::default()
                }
            });
            entry.squad_count += 1;
            let v = vals[i];
            if v > 0 {
                entry.total_value = entry.total_value.saturating_add(v);
                entry.val_count += 1;
            }
            let wk = wwk[i];
            if wk > 0 {
                entry.total_wage_wk = entry.total_wage_wk.saturating_add(wk);
            }
            let ag = ages[i];
            if ag != 0xFF {
                entry.age_sum += ag as u32;
                entry.age_cnt += 1;
            }
            let ca = cas[i];
            if ca > 0 {
                entry.ca_vals.push(ca);
            }
            let pa = pas[i];
            if pa >= 0 {
                entry.pa_sum += pa as u64;
                entry.pa_cnt += 1;
                if ag != 0xFF && ag <= 21 && pa >= 150 {
                    entry.wonderkids = entry.wonderkids.saturating_add(1);
                }
            }
            if i < dp_pca.len() && dp_pca[i] != DEV_NONE {
                entry.pca_sum += dp_pca[i] as f64 * 0.01;
                entry.pca_cnt += 1;
            }
            if i < bip.len() && bip[i] != SCORE_NONE {
                entry.ip_sum += bip[i] as f64 * 0.1;
                entry.ip_cnt += 1;
            }
            if i < boop.len() && boop[i] != SCORE_NONE {
                entry.oop_sum += boop[i] as f64 * 0.1;
                entry.oop_cnt += 1;
            }
            let g = goals[i] as u32;
            entry.total_goals = entry.total_goals.saturating_add(g);
            if (fl & FLAG_AVGR_NONE) == 0 && avgr[i] > 0 {
                entry.avgr_sum += avgr[i] as f64 * 0.01;
                entry.avgr_cnt += 1;
            }
            let gen_enc = (fl >> FLAG_GENDER_SHIFT) & 3;
            if gen_enc == 1 {
                entry.gender_men += 1;
            } else if gen_enc == 2 {
                entry.gender_women += 1;
            }
            let p_uid = uids[i].max(0) as u32;
            let cand_score = (v.max(0), g, p_uid);
            if !entry.has_top_player || cand_score > entry.top_player_score {
                entry.has_top_player = true;
                entry.top_player_score = cand_score;
                entry.top_player_idx = i;
            }
        }

        let player_name_at = |idx: usize| -> String {
            let mut buf = Vec::with_capacity(32);
            if let Some(a) = nf_sp.get(idx) {
                buf.extend_from_slice(a);
            }
            if let Some(b) = nr_sp.get(idx) {
                buf.extend_from_slice(b);
            }
            String::from_utf8_lossy(&buf).into_owned()
        };

        let cc_map = store.get_club_colors_map();
        let make_row = |cuid: i64,
                        m_opt: Option<&ClubMetaEntry>,
                        mut agg_opt: Option<ClubPlayerAgg>|
         -> ClubRow {
            let (
                squad_count,
                total_value,
                avg_value,
                total_wage_yr,
                avg_age,
                avg_ca,
                top11_ca,
                avg_pa,
                avg_proj_ca,
                avg_ip,
                avg_oop,
                wonderkids,
                avg_rating,
                total_goals,
                top_player_uid,
                top_player_name,
                inf_gender,
                fb_rep,
                fb_name,
            ) = if let Some(ref mut a) = agg_opt {
                let sc = a.squad_count;
                let tv = a.total_value;
                let av = if a.val_count > 0 {
                    tv / a.val_count as i64
                } else {
                    0
                };
                let wyr = a.total_wage_wk.saturating_mul(52);
                let a_age = if a.age_cnt > 0 {
                    a.age_sum as f32 / a.age_cnt as f32
                } else {
                    f32::NAN
                };
                let (a_ca, t11_ca) = if !a.ca_vals.is_empty() {
                    let sum_all: u64 = a.ca_vals.iter().map(|&x| x as u64).sum();
                    let mean_all = sum_all as f32 / a.ca_vals.len() as f32;
                    a.ca_vals.sort_unstable_by(|x, y| y.cmp(x));
                    let k11 = a.ca_vals.len().min(11);
                    let sum11: u64 = a.ca_vals[..k11].iter().map(|&x| x as u64).sum();
                    (mean_all, sum11 as f32 / k11 as f32)
                } else {
                    (f32::NAN, f32::NAN)
                };
                let a_pa = if a.pa_cnt > 0 {
                    a.pa_sum as f32 / a.pa_cnt as f32
                } else {
                    f32::NAN
                };
                let a_pca = if a.pca_cnt > 0 {
                    (a.pca_sum / a.pca_cnt as f64) as f32
                } else {
                    f32::NAN
                };
                let a_ip = if a.ip_cnt > 0 {
                    (a.ip_sum / a.ip_cnt as f64) as f32
                } else {
                    f32::NAN
                };
                let a_oop = if a.oop_cnt > 0 {
                    (a.oop_sum / a.oop_cnt as f64) as f32
                } else {
                    f32::NAN
                };
                let a_rt = if a.avgr_cnt > 0 {
                    (a.avgr_sum / a.avgr_cnt as f64) as f32
                } else {
                    f32::NAN
                };
                let (tp_uid, tp_nm) = if a.has_top_player {
                    (
                        uids[a.top_player_idx].max(0) as u32,
                        player_name_at(a.top_player_idx),
                    )
                } else {
                    (0, String::new())
                };
                let ig = if a.gender_women > a.gender_men {
                    1i8
                } else if a.gender_men > 0 {
                    0i8
                } else {
                    -1i8
                };
                (
                    sc,
                    tv,
                    av,
                    wyr,
                    a_age,
                    a_ca,
                    t11_ca,
                    a_pa,
                    a_pca,
                    a_ip,
                    a_oop,
                    a.wonderkids,
                    a_rt,
                    a.total_goals,
                    tp_uid,
                    tp_nm,
                    ig,
                    a.fallback_rep,
                    std::mem::take(&mut a.fallback_name),
                )
            } else {
                (
                    0,
                    0,
                    0,
                    0,
                    f32::NAN,
                    f32::NAN,
                    f32::NAN,
                    f32::NAN,
                    f32::NAN,
                    f32::NAN,
                    f32::NAN,
                    0,
                    f32::NAN,
                    0,
                    0,
                    String::new(),
                    -1,
                    -1,
                    String::new(),
                )
            };

            let (
                name,
                short_name,
                nation_id,
                nation_name,
                nation_key,
                league_name,
                manager_name,
                reputation,
                gender,
                display_pos,
                live_pts,
                balance,
                transfer_budget,
                academy,
                youth_rec,
                mgr_ca,
                mgr_age,
                mgr_nation_id,
                flags_b,
                bg_rgb,
                fg_rgb,
            ) = if let Some(m) = m_opt {
                let dpos = if m.live_pos > 0 {
                    m.live_pos
                } else if m.last_pos > 0 {
                    m.last_pos
                } else {
                    -1
                };
                let rep = if m.reputation >= 0 {
                    m.reputation
                } else {
                    fb_rep
                };
                let g_eff = if m.gender >= 0 { m.gender } else { inf_gender };
                let nm = if !m.name.is_empty() {
                    m.name.clone()
                } else {
                    fb_name
                };
                let (bg_c, fg_c) = if m.bg_rgb != CLUB_COLOR_NONE {
                    (m.bg_rgb, m.fg_rgb)
                } else {
                    cc_map
                        .get(&cuid)
                        .copied()
                        .unwrap_or((CLUB_COLOR_NONE, CLUB_COLOR_NONE))
                };
                (
                    nm,
                    m.short_name.clone(),
                    m.nation_id,
                    m.nation_name.clone(),
                    m.nation_key.clone(),
                    m.league_name.clone(),
                    m.manager_name.clone(),
                    rep,
                    g_eff,
                    dpos,
                    m.live_pts,
                    m.balance,
                    m.transfer_budget,
                    m.academy,
                    m.youth_rec,
                    m.mgr_ca,
                    m.mgr_age,
                    m.mgr_nation_id,
                    m.flags,
                    bg_c,
                    fg_c,
                )
            } else {
                let (bg_c, fg_c) = cc_map
                    .get(&cuid)
                    .copied()
                    .unwrap_or((CLUB_COLOR_NONE, CLUB_COLOR_NONE));
                (
                    fb_name,
                    String::new(),
                    -1,
                    String::new(),
                    String::new(),
                    String::new(),
                    String::new(),
                    fb_rep,
                    inf_gender,
                    -1,
                    i16::MIN,
                    i64::MIN,
                    i64::MIN,
                    0,
                    0,
                    -1,
                    255,
                    -1,
                    0,
                    bg_c,
                    fg_c,
                )
            };

            let mut folded_name = Vec::new();
            fold_ascii_diacritic(name.as_bytes(), &mut folded_name);
            let mut folded_nation = Vec::new();
            fold_ascii_diacritic(nation_name.as_bytes(), &mut folded_nation);
            let mut folded_league = Vec::new();
            fold_ascii_diacritic(league_name.as_bytes(), &mut folded_league);
            let mut folded_manager = Vec::new();
            fold_ascii_diacritic(manager_name.as_bytes(), &mut folded_manager);
            let mut folded_top_player = Vec::new();
            fold_ascii_diacritic(top_player_name.as_bytes(), &mut folded_top_player);

            let mut folded_search = Vec::with_capacity(
                folded_name.len()
                    + short_name.len()
                    + folded_manager.len()
                    + folded_nation.len()
                    + folded_league.len()
                    + 8,
            );
            folded_search.extend_from_slice(&folded_name);
            if !short_name.is_empty() {
                folded_search.push(b' ');
                fold_ascii_diacritic(short_name.as_bytes(), &mut folded_search);
            }
            if !folded_manager.is_empty() {
                folded_search.push(b' ');
                folded_search.extend_from_slice(&folded_manager);
            }
            if !folded_nation.is_empty() {
                folded_search.push(b' ');
                folded_search.extend_from_slice(&folded_nation);
            }
            if !folded_league.is_empty() {
                folded_search.push(b' ');
                folded_search.extend_from_slice(&folded_league);
            }

            ClubRow {
                club_uid: cuid,
                total_value,
                avg_value,
                total_wage_yr,
                balance,
                transfer_budget,
                reputation,
                nation_id,
                mgr_nation_id,
                squad_count,
                total_goals,
                top_player_uid,
                avg_age,
                avg_ca,
                top11_ca,
                avg_pa,
                avg_proj_ca,
                avg_ip,
                avg_oop,
                avg_rating,
                display_pos,
                live_pts,
                mgr_ca,
                wonderkids,
                mgr_age,
                academy,
                youth_rec,
                flags: flags_b,
                bg_rgb,
                fg_rgb,
                gender,
                name,
                nation_name,
                nation_key,
                league_name,
                manager_name,
                top_player_name,
                folded_search,
                folded_name,
                folded_nation,
                folded_league,
                folded_manager,
                folded_top_player,
            }
        };

        let mut rows: Vec<ClubRow> = Vec::with_capacity(
            meta.map(|m| m.entries.len()).unwrap_or(0).max(agg_map.len()),
        );
        let mut loaded_count = 0u32;
        if let Some(mb) = meta {
            for m in &mb.entries {
                let agg_opt = agg_map.remove(&m.club_uid);
                // Keep club if it has players, a manager, loaded league/finances, or is managed club
                if agg_opt.is_none()
                    && m.manager_name.is_empty()
                    && (m.flags & 0b11) == 0
                    && m.balance == i64::MIN
                {
                    continue;
                }
                let row = make_row(m.club_uid, Some(m), agg_opt);
                if (row.flags & 2) != 0 || row.balance != i64::MIN {
                    loaded_count += 1;
                }
                rows.push(row);
            }
        }
        for (cuid, agg) in agg_map.into_iter() {
            let row = make_row(cuid, None, Some(agg));
            rows.push(row);
        }

        Arc::new(Self { rows, loaded_count })
    }
}

#[inline]
fn cmp_opt_f32(a: f32, b: f32, desc: bool) -> std::cmp::Ordering {
    let fa = a.is_finite();
    let fb = b.is_finite();
    match (fa, fb) {
        (true, true) => {
            if desc {
                b.total_cmp(&a)
            } else {
                a.total_cmp(&b)
            }
        }
        (true, false) => std::cmp::Ordering::Less,
        (false, true) => std::cmp::Ordering::Greater,
        (false, false) => std::cmp::Ordering::Equal,
    }
}

#[inline]
fn cmp_opt_i64(a: i64, b: i64, none_v: i64, desc: bool) -> std::cmp::Ordering {
    let va = a != none_v;
    let vb = b != none_v;
    match (va, vb) {
        (true, true) => {
            if desc {
                b.cmp(&a)
            } else {
                a.cmp(&b)
            }
        }
        (true, false) => std::cmp::Ordering::Less,
        (false, true) => std::cmp::Ordering::Greater,
        (false, false) => std::cmp::Ordering::Equal,
    }
}

#[inline]
fn cmp_opt_pos_i64(a: i64, b: i64, desc: bool) -> std::cmp::Ordering {
    let va = a > 0;
    let vb = b > 0;
    match (va, vb) {
        (true, true) => {
            if desc {
                b.cmp(&a)
            } else {
                a.cmp(&b)
            }
        }
        (true, false) => std::cmp::Ordering::Less,
        (false, true) => std::cmp::Ordering::Greater,
        (false, false) => std::cmp::Ordering::Equal,
    }
}

#[inline]
fn cmp_opt_str(a: &[u8], b: &[u8], desc: bool) -> std::cmp::Ordering {
    let va = !a.is_empty();
    let vb = !b.is_empty();
    match (va, vb) {
        (true, true) => {
            if desc {
                b.cmp(a)
            } else {
                a.cmp(b)
            }
        }
        (true, false) => std::cmp::Ordering::Less,
        (false, true) => std::cmp::Ordering::Greater,
        (false, false) => std::cmp::Ordering::Equal,
    }
}

/// Filter + Sort Clubs in Rust -> Flat zero-dict binary buffer for _ClubsTableModel.
#[allow(clippy::too_many_arguments)]
pub fn query_clubs_packed(
    cache: &ClubsCache,
    query_utf8: &[u8],
    nation_id_filter: i32,
    league_filter_utf8: &[u8],
    gender_filter: i8, // 0=Men, 1=Women, -1=All
    min_squad: u32,
    loaded_only: bool,
    has_manager_only: bool,
    sort_col: u8,
    sort_desc: bool,
    privacy_flags: u8, // bit0=hide_ca, bit1=hide_pa, bit2=hide_proj_ca, bit3=hide_dwrs, bit4=hide_reputation
) -> Vec<u8> {
    let mut q_fold = Vec::new();
    let q_trim = String::from_utf8_lossy(query_utf8).trim().as_bytes().to_vec();
    if !q_trim.is_empty() {
        fold_ascii_diacritic(&q_trim, &mut q_fold);
    }
    let mut l_fold = Vec::new();
    let l_trim = String::from_utf8_lossy(league_filter_utf8)
        .trim()
        .as_bytes()
        .to_vec();
    if !l_trim.is_empty() {
        fold_ascii_diacritic(&l_trim, &mut l_fold);
    }

    let hide_ca = (privacy_flags & 1) != 0;
    let hide_pa = (privacy_flags & 2) != 0;
    let hide_proj = (privacy_flags & 4) != 0;
    let hide_dwrs = (privacy_flags & 8) != 0;
    let hide_rep = (privacy_flags & 16) != 0;

    // Disallow sorting by privacy-hidden columns (force DESC on fallback to squad value!)
    let (eff_sort, eff_desc) = match sort_col {
        5 | 12 | 13 if hide_ca => (7, true),
        10 if hide_rep => (7, true),
        14 | 18 if hide_pa => (7, true),
        15 if hide_proj => (7, true),
        16 | 17 if hide_dwrs => (7, true),
        other => (other, sort_desc),
    };

    let mut matched: Vec<usize> = Vec::with_capacity(cache.rows.len().min(4096));
    for (idx, r) in cache.rows.iter().enumerate() {
        if r.squad_count < min_squad {
            continue;
        }
        if gender_filter == 0 && r.gender == 1 {
            continue;
        }
        if gender_filter == 1 && r.gender != 1 {
            continue;
        }
        if nation_id_filter >= 0 && r.nation_id != nation_id_filter {
            continue;
        }
        if loaded_only && (r.flags & 2) == 0 && r.balance == i64::MIN {
            continue;
        }
        if has_manager_only && r.manager_name.is_empty() {
            continue;
        }
        if !l_fold.is_empty() && r.folded_league != l_fold {
            continue;
        }
        if !q_fold.is_empty() && !contains_subslice(&r.folded_search, &q_fold) {
            continue;
        }
        matched.push(idx);
    }

    matched.sort_unstable_by(|&ia, &ib| {
        let a = &cache.rows[ia];
        let b = &cache.rows[ib];
        let ord = match eff_sort {
            0 => cmp_opt_str(&a.folded_name, &b.folded_name, eff_desc),
            1 => cmp_opt_str(&a.folded_nation, &b.folded_nation, eff_desc),
            2 => cmp_opt_str(&a.folded_league, &b.folded_league, eff_desc),
            3 => cmp_opt_pos_i64(a.display_pos as i64, b.display_pos as i64, eff_desc),
            4 => cmp_opt_str(&a.folded_manager, &b.folded_manager, eff_desc),
            5 => cmp_opt_i64(a.mgr_ca as i64, b.mgr_ca as i64, -1, eff_desc),
            6 => {
                if eff_desc {
                    b.squad_count.cmp(&a.squad_count)
                } else {
                    a.squad_count.cmp(&b.squad_count)
                }
            }
            7 => cmp_opt_pos_i64(a.total_value, b.total_value, eff_desc),
            8 => cmp_opt_pos_i64(a.avg_value, b.avg_value, eff_desc),
            9 => cmp_opt_pos_i64(a.total_wage_yr, b.total_wage_yr, eff_desc),
            10 => cmp_opt_i64(a.reputation as i64, b.reputation as i64, -1, eff_desc),
            11 => cmp_opt_f32(a.avg_age, b.avg_age, eff_desc),
            12 => cmp_opt_f32(a.avg_ca, b.avg_ca, eff_desc),
            13 => cmp_opt_f32(a.top11_ca, b.top11_ca, eff_desc),
            14 => cmp_opt_f32(a.avg_pa, b.avg_pa, eff_desc),
            15 => cmp_opt_f32(a.avg_proj_ca, b.avg_proj_ca, eff_desc),
            16 => cmp_opt_f32(a.avg_ip, b.avg_ip, eff_desc),
            17 => cmp_opt_f32(a.avg_oop, b.avg_oop, eff_desc),
            18 => {
                if eff_desc {
                    b.wonderkids.cmp(&a.wonderkids)
                } else {
                    a.wonderkids.cmp(&b.wonderkids)
                }
            }
            19 => cmp_opt_f32(a.avg_rating, b.avg_rating, eff_desc),
            20 => {
                if eff_desc {
                    b.total_goals.cmp(&a.total_goals)
                } else {
                    a.total_goals.cmp(&b.total_goals)
                }
            }
            21 => cmp_opt_i64(a.balance, b.balance, i64::MIN, eff_desc),
            22 => cmp_opt_i64(a.transfer_budget, b.transfer_budget, i64::MIN, eff_desc),
            23 => cmp_opt_str(&a.folded_top_player, &b.folded_top_player, eff_desc),
            _ => cmp_opt_pos_i64(a.total_value, b.total_value, true),
        };
        ord.then_with(|| b.total_value.cmp(&a.total_value))
            .then_with(|| a.folded_name.cmp(&b.folded_name))
    });

    let n_m = matched.len();
    let mut s_name = Vec::with_capacity(n_m * 18);
    let mut o_name = Vec::with_capacity(n_m + 1);
    o_name.push(0u32);
    let mut s_nat = Vec::with_capacity(n_m * 10);
    let mut o_nat = Vec::with_capacity(n_m + 1);
    o_nat.push(0u32);
    let mut s_nkey = Vec::with_capacity(n_m * 4);
    let mut o_nkey = Vec::with_capacity(n_m + 1);
    o_nkey.push(0u32);
    let mut s_lg = Vec::with_capacity(n_m * 12);
    let mut o_lg = Vec::with_capacity(n_m + 1);
    o_lg.push(0u32);
    let mut s_mgr = Vec::with_capacity(n_m * 16);
    let mut o_mgr = Vec::with_capacity(n_m + 1);
    o_mgr.push(0u32);
    let mut s_tp = Vec::with_capacity(n_m * 16);
    let mut o_tp = Vec::with_capacity(n_m + 1);
    o_tp.push(0u32);

    let mut out = Vec::with_capacity(16 + n_m * 180 + 128);
    out.extend_from_slice(&(cache.rows.len() as u32).to_le_bytes());
    out.extend_from_slice(&(n_m as u32).to_le_bytes());
    out.extend_from_slice(&cache.loaded_count.to_le_bytes());
    out.extend_from_slice(&0u32.to_le_bytes());

    for &idx in &matched {
        let r = &cache.rows[idx];
        let avg_ca = if hide_ca { f32::NAN } else { r.avg_ca };
        let top11_ca = if hide_ca { f32::NAN } else { r.top11_ca };
        let mgr_ca = if hide_ca { -1i16 } else { r.mgr_ca };
        let avg_pa = if hide_pa { f32::NAN } else { r.avg_pa };
        let wonderkids = if hide_pa { 0xFFFFu16 } else { r.wonderkids };
        let avg_proj = if hide_proj { f32::NAN } else { r.avg_proj_ca };
        let avg_ip = if hide_dwrs { f32::NAN } else { r.avg_ip };
        let avg_oop = if hide_dwrs { f32::NAN } else { r.avg_oop };
        let rep = if hide_rep { -1i32 } else { r.reputation };

        // 124-byte fixed struct: <6q3i3I8f3hH4B2I
        out.extend_from_slice(&r.club_uid.to_le_bytes());
        out.extend_from_slice(&r.total_value.to_le_bytes());
        out.extend_from_slice(&r.avg_value.to_le_bytes());
        out.extend_from_slice(&r.total_wage_yr.to_le_bytes());
        out.extend_from_slice(&r.balance.to_le_bytes());
        out.extend_from_slice(&r.transfer_budget.to_le_bytes());
        out.extend_from_slice(&rep.to_le_bytes());
        out.extend_from_slice(&r.nation_id.to_le_bytes());
        out.extend_from_slice(&r.mgr_nation_id.to_le_bytes());
        out.extend_from_slice(&r.squad_count.to_le_bytes());
        out.extend_from_slice(&r.total_goals.to_le_bytes());
        out.extend_from_slice(&r.top_player_uid.to_le_bytes());
        out.extend_from_slice(&r.avg_age.to_le_bytes());
        out.extend_from_slice(&avg_ca.to_le_bytes());
        out.extend_from_slice(&top11_ca.to_le_bytes());
        out.extend_from_slice(&avg_pa.to_le_bytes());
        out.extend_from_slice(&avg_proj.to_le_bytes());
        out.extend_from_slice(&avg_ip.to_le_bytes());
        out.extend_from_slice(&avg_oop.to_le_bytes());
        out.extend_from_slice(&r.avg_rating.to_le_bytes());
        out.extend_from_slice(&r.display_pos.to_le_bytes());
        out.extend_from_slice(&r.live_pts.to_le_bytes());
        out.extend_from_slice(&mgr_ca.to_le_bytes());
        out.extend_from_slice(&wonderkids.to_le_bytes());
        out.push(r.mgr_age);
        out.push(r.academy);
        out.push(r.youth_rec);
        out.push(r.flags);
        out.extend_from_slice(&r.bg_rgb.to_le_bytes());
        out.extend_from_slice(&r.fg_rgb.to_le_bytes());

        s_name.extend_from_slice(r.name.as_bytes());
        o_name.push(s_name.len() as u32);
        s_nat.extend_from_slice(r.nation_name.as_bytes());
        o_nat.push(s_nat.len() as u32);
        s_nkey.extend_from_slice(r.nation_key.as_bytes());
        o_nkey.push(s_nkey.len() as u32);
        s_lg.extend_from_slice(r.league_name.as_bytes());
        o_lg.push(s_lg.len() as u32);
        s_mgr.extend_from_slice(r.manager_name.as_bytes());
        o_mgr.push(s_mgr.len() as u32);
        s_tp.extend_from_slice(r.top_player_name.as_bytes());
        o_tp.push(s_tp.len() as u32);
    }

    let push_arena = |dst: &mut Vec<u8>, offs: &[u32], bytes: &[u8]| {
        for &o in offs {
            dst.extend_from_slice(&o.to_le_bytes());
        }
        dst.extend_from_slice(&(bytes.len() as u32).to_le_bytes());
        dst.extend_from_slice(bytes);
    };
    push_arena(&mut out, &o_name, &s_name);
    push_arena(&mut out, &o_nat, &s_nat);
    push_arena(&mut out, &o_nkey, &s_nkey);
    push_arena(&mut out, &o_lg, &s_lg);
    push_arena(&mut out, &o_mgr, &s_mgr);
    push_arena(&mut out, &o_tp, &s_tp);
    out
}

/// Instant Nation & League facet counts for Clubs workspace dropdowns.
pub fn query_clubs_facets_packed(
    cache: &ClubsCache,
    gender_filter: i8,
    min_squad: u32,
) -> Vec<u8> {
    let mut nat_map: HashMap<i32, (&str, &str, u32)> = HashMap::new();
    let mut lg_map: HashMap<&str, u32> = HashMap::new();
    for r in &cache.rows {
        if r.squad_count < min_squad {
            continue;
        }
        if gender_filter == 0 && r.gender == 1 {
            continue;
        }
        if gender_filter == 1 && r.gender != 1 {
            continue;
        }
        if r.nation_id >= 0 && !r.nation_name.is_empty() {
            nat_map
                .entry(r.nation_id)
                .and_modify(|e| e.2 += 1)
                .or_insert((r.nation_name.as_str(), r.nation_key.as_str(), 1));
        }
        if !r.league_name.is_empty() {
            *lg_map.entry(r.league_name.as_str()).or_insert(0) += 1;
        }
    }
    let mut nats: Vec<(i32, &str, &str, u32)> = nat_map
        .into_iter()
        .map(|(nid, (nm, nk, cnt))| (nid, nm, nk, cnt))
        .collect();
    nats.sort_unstable_by(|a, b| b.3.cmp(&a.3).then_with(|| a.1.cmp(b.1)));

    let mut lgs: Vec<(&str, u32)> = lg_map.into_iter().collect();
    lgs.sort_unstable_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(b.0)));

    let mut out = Vec::with_capacity(16 + nats.len() * 28 + lgs.len() * 24);
    out.extend_from_slice(&(nats.len() as u32).to_le_bytes());
    for (nid, nm, nk, cnt) in nats {
        out.extend_from_slice(&nid.to_le_bytes());
        out.extend_from_slice(&cnt.to_le_bytes());
        let nmb = nm.as_bytes();
        let nkb = nk.as_bytes();
        out.extend_from_slice(&(nmb.len().min(65535) as u16).to_le_bytes());
        out.extend_from_slice(&nmb[..nmb.len().min(65535)]);
        out.extend_from_slice(&(nkb.len().min(65535) as u16).to_le_bytes());
        out.extend_from_slice(&nkb[..nkb.len().min(65535)]);
    }
    out.extend_from_slice(&(lgs.len() as u32).to_le_bytes());
    for (lg, cnt) in lgs {
        out.extend_from_slice(&cnt.to_le_bytes());
        let lb = lg.as_bytes();
        out.extend_from_slice(&(lb.len().min(65535) as u16).to_le_bytes());
        out.extend_from_slice(&lb[..lb.len().min(65535)]);
    }
    out
}
