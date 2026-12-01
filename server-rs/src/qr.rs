//! QR codes (byte mode, EC level M, versions 1-13) as SVG. A direct port of the encoder in server/accounts.py.

const QR_M: [(usize, &[(usize, usize)]); 13] = [
    (10, &[(1, 16)]),
    (16, &[(1, 28)]),
    (26, &[(1, 44)]),
    (18, &[(2, 32)]),
    (24, &[(2, 43)]),
    (16, &[(4, 27)]),
    (18, &[(4, 31)]),
    (22, &[(2, 38), (2, 39)]),
    (22, &[(3, 36), (2, 37)]),
    (26, &[(4, 43), (1, 44)]),
    (30, &[(1, 50), (4, 51)]),
    (22, &[(6, 36), (2, 37)]),
    (22, &[(8, 37), (1, 38)]),
];

const QR_ALIGN: [&[usize]; 13] = [
    &[],
    &[6, 18],
    &[6, 22],
    &[6, 26],
    &[6, 30],
    &[6, 34],
    &[6, 22, 38],
    &[6, 24, 42],
    &[6, 26, 46],
    &[6, 28, 50],
    &[6, 30, 54],
    &[6, 32, 58],
    &[6, 34, 62],
];

struct Gf {
    exp: [u8; 512],
    log: [usize; 256],
}

fn gf() -> Gf {
    let mut exp = [0u8; 512];
    let mut log = [0usize; 256];
    let mut x: u32 = 1;
    for i in 0..255 {
        exp[i] = x as u8;
        log[x as usize] = i;
        x <<= 1;
        if x & 0x100 != 0 {
            x ^= 0x11D;
        }
    }
    for i in 255..512 {
        exp[i] = exp[i - 255];
    }
    Gf { exp, log }
}

fn gf_mul(g: &Gf, a: u8, b: u8) -> u8 {
    if a == 0 || b == 0 {
        0
    } else {
        g.exp[g.log[a as usize] + g.log[b as usize]]
    }
}

fn rs_ec(g: &Gf, data: &[u8], n: usize) -> Vec<u8> {
    let mut gen: Vec<u8> = vec![1];
    for i in 0..n {
        let mut nxt = vec![0u8; gen.len() + 1];
        for (j, &c) in gen.iter().enumerate() {
            nxt[j] ^= c;
            nxt[j + 1] ^= gf_mul(g, c, g.exp[i]);
        }
        gen = nxt;
    }
    let mut rem = vec![0u8; n];
    for &b in data {
        let f = b ^ rem[0];
        rem.remove(0);
        rem.push(0);
        for j in 0..n {
            rem[j] ^= gf_mul(g, gen[j + 1], f);
        }
    }
    rem
}

fn codewords(data: &[u8]) -> Option<(usize, Vec<u8>)> {
    let g = gf();
    let mut chosen = None;
    for ver in 1..=13usize {
        let (_, groups) = QR_M[ver - 1];
        let cap: usize = groups.iter().map(|(n, k)| n * k).sum();
        let cbits = if ver <= 9 { 8 } else { 16 };
        if 4 + cbits + 8 * data.len() <= cap * 8 {
            chosen = Some((ver, cap, cbits));
            break;
        }
    }
    let (ver, cap, cbits) = chosen?;
    let (ec, groups) = QR_M[ver - 1];
    let mut bits: Vec<u8> = vec![0, 1, 0, 0];
    for i in (0..cbits).rev() {
        bits.push(((data.len() >> i) & 1) as u8);
    }
    for &b in data {
        for i in (0..8).rev() {
            bits.push((b >> i) & 1);
        }
    }
    let term = std::cmp::min(4, cap * 8 - bits.len());
    bits.extend(std::iter::repeat(0).take(term));
    while bits.len() % 8 != 0 {
        bits.push(0);
    }
    let mut cw: Vec<u8> = bits.chunks(8).map(|c| c.iter().fold(0u8, |a, &b| (a << 1) | b)).collect();
    let pad = [0xECu8, 0x11u8];
    let mut i = 0;
    while cw.len() < cap {
        cw.push(pad[i % 2]);
        i += 1;
    }
    let mut blocks: Vec<Vec<u8>> = Vec::new();
    let mut pos = 0;
    for &(n, k) in groups {
        for _ in 0..n {
            blocks.push(cw[pos..pos + k].to_vec());
            pos += k;
        }
    }
    let ecs: Vec<Vec<u8>> = blocks.iter().map(|b| rs_ec(&g, b, ec)).collect();
    let mut out = Vec::new();
    let longest = blocks.iter().map(|b| b.len()).max().unwrap_or(0);
    for i in 0..longest {
        for b in &blocks {
            if i < b.len() {
                out.push(b[i]);
            }
        }
    }
    for i in 0..ec {
        for e in &ecs {
            out.push(e[i]);
        }
    }
    Some((ver, out))
}

fn bch(value: u32, bits: i32, poly: u32, plen: i32) -> u32 {
    let mut v = value << (plen - 1);
    let mut i = bits + plen - 2;
    while i > plen - 2 {
        if (v >> i) & 1 == 1 {
            v ^= poly << (i - (plen - 1));
        }
        i -= 1;
    }
    (value << (plen - 1)) | v
}

fn mask(mi: usize, r: usize, c: usize) -> bool {
    match mi {
        0 => (r + c) % 2 == 0,
        1 => r % 2 == 0,
        2 => c % 3 == 0,
        3 => (r + c) % 3 == 0,
        4 => (r / 2 + c / 3) % 2 == 0,
        5 => (r * c) % 2 + (r * c) % 3 == 0,
        6 => ((r * c) % 2 + (r * c) % 3) % 2 == 0,
        _ => ((r + c) % 2 + (r * c) % 3) % 2 == 0,
    }
}

fn penalty(m: &[Vec<u8>]) -> i64 {
    let n = m.len();
    let mut score: i64 = 0;
    let p1: [u8; 11] = [1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0];
    let p2: [u8; 11] = [0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1];
    let mut lines: Vec<Vec<u8>> = m.to_vec();
    for c in 0..n {
        lines.push((0..n).map(|r| m[r][c]).collect());
    }
    for line in &lines {
        let mut run: i64 = 1;
        for i in 1..n {
            if line[i] == line[i - 1] {
                run += 1;
            } else {
                if run >= 5 {
                    score += run - 2;
                }
                run = 1;
            }
        }
        if run >= 5 {
            score += run - 2;
        }
        if n >= 11 {
            for i in 0..(n - 10) {
                let seg = &line[i..i + 11];
                if seg == p1 || seg == p2 {
                    score += 40;
                }
            }
        }
    }
    for r in 0..n - 1 {
        for c in 0..n - 1 {
            if m[r][c] == m[r][c + 1] && m[r][c] == m[r + 1][c] && m[r][c] == m[r + 1][c + 1] {
                score += 3;
            }
        }
    }
    let dark: i64 = m.iter().map(|row| row.iter().map(|&x| x as i64).sum::<i64>()).sum();
    let nn = (n * n) as i64;
    score += 10 * ((dark * 20 - nn * 10).abs() / nn);
    score
}

/// Rows of 0/1 (1 = dark), no quiet zone. None when the text is too long for version 13.
pub fn matrix(text: &str) -> Option<Vec<Vec<u8>>> {
    let (ver, cw) = codewords(text.as_bytes())?;
    let n = 17 + 4 * ver;
    let mut m = vec![vec![0u8; n]; n];
    let mut func = vec![vec![false; n]; n];

    fn put(m: &mut [Vec<u8>], func: &mut [Vec<bool>], r: usize, c: usize, v: bool) {
        m[r][c] = if v { 1 } else { 0 };
        func[r][c] = true;
    }

    let ni = n as i64;
    let finder = |m: &mut Vec<Vec<u8>>, func: &mut Vec<Vec<bool>>, r0: i64, c0: i64| {
        for dr in -1..8i64 {
            for dc in -1..8i64 {
                let (r, c) = (r0 + dr, c0 + dc);
                if r >= 0 && r < ni && c >= 0 && c < ni {
                    let inside = (0..=6).contains(&dr) && (0..=6).contains(&dc);
                    let v = inside && (dr == 0 || dr == 6 || dc == 0 || dc == 6 || ((2..=4).contains(&dr) && (2..=4).contains(&dc)));
                    put(m, func, r as usize, c as usize, v);
                }
            }
        }
    };
    finder(&mut m, &mut func, 0, 0);
    finder(&mut m, &mut func, 0, ni - 7);
    finder(&mut m, &mut func, ni - 7, 0);
    let al = QR_ALIGN[ver - 1];
    for &r0 in al {
        for &c0 in al {
            if func[r0][c0] {
                continue;
            }
            for dr in -2..3i64 {
                for dc in -2..3i64 {
                    let v = std::cmp::max(dr.abs(), dc.abs()) != 1;
                    put(&mut m, &mut func, (r0 as i64 + dr) as usize, (c0 as i64 + dc) as usize, v);
                }
            }
        }
    }
    for i in 8..(n - 8) {
        if !func[6][i] {
            put(&mut m, &mut func, 6, i, i % 2 == 0);
        }
        if !func[i][6] {
            put(&mut m, &mut func, i, 6, i % 2 == 0);
        }
    }
    put(&mut m, &mut func, n - 8, 8, true);
    for i in 0..9 {
        if !func[8][i] {
            put(&mut m, &mut func, 8, i, false);
        }
        if !func[i][8] {
            put(&mut m, &mut func, i, 8, false);
        }
    }
    for i in 0..8 {
        put(&mut m, &mut func, 8, n - 1 - i, false);
        let keep = m[n - 1 - i][8] == 1;
        put(&mut m, &mut func, n - 1 - i, 8, keep);
    }
    if ver >= 7 {
        let vbits = bch(ver as u32, 6, 0x1F25, 13);
        for i in 0..18usize {
            let b = (vbits >> i) & 1 == 1;
            put(&mut m, &mut func, i / 3, n - 11 + i % 3, b);
            put(&mut m, &mut func, n - 11 + i % 3, i / 3, b);
        }
    }
    let mut bits: Vec<u8> = Vec::with_capacity(cw.len() * 8);
    for &b in &cw {
        for i in (0..8).rev() {
            bits.push((b >> i) & 1);
        }
    }
    let mut k = 0usize;
    let mut c: i64 = ni - 1;
    let mut up = true;
    while c > 0 {
        if c == 6 {
            c -= 1;
        }
        let rows: Vec<usize> = if up { (0..n).rev().collect() } else { (0..n).collect() };
        for r in rows {
            for cc in [c as usize, (c - 1) as usize] {
                if !func[r][cc] {
                    m[r][cc] = if k < bits.len() { bits[k] } else { 0 };
                    k += 1;
                }
            }
        }
        up = !up;
        c -= 2;
    }
    let mut best: Option<(i64, Vec<Vec<u8>>)> = None;
    for mi in 0..8usize {
        let mut t = m.clone();
        for r in 0..n {
            for c in 0..n {
                if !func[r][c] && mask(mi, r, c) {
                    t[r][c] ^= 1;
                }
            }
        }
        let fbits = bch(mi as u32, 5, 0x537, 11) ^ 0x5412;
        for i in 0..15usize {
            let b = ((fbits >> i) & 1) as u8;
            if i < 6 {
                t[i][8] = b;
            } else if i == 6 {
                t[7][8] = b;
            } else if i == 7 {
                t[8][8] = b;
            } else if i == 8 {
                t[8][7] = b;
            } else {
                t[8][14 - i] = b;
            }
            if i < 8 {
                t[8][n - 1 - i] = b;
            } else {
                t[n - 15 + i][8] = b;
            }
        }
        let p = penalty(&t);
        if best.as_ref().map(|(bp, _)| p < *bp).unwrap_or(true) {
            best = Some((p, t));
        }
    }
    best.map(|(_, t)| t)
}

pub fn svg(text: &str) -> Option<String> {
    let (scale, quiet) = (8usize, 4usize);
    let m = matrix(text)?;
    let n = m.len();
    let size = (n + 2 * quiet) * scale;
    let mut path = String::new();
    for (r, row) in m.iter().enumerate() {
        let mut c = 0;
        while c < n {
            if row[c] == 1 {
                let s = c;
                while c < n && row[c] == 1 {
                    c += 1;
                }
                path.push_str(&format!("M{} {}h{}v1h-{}z", s + quiet, r + quiet, c - s, c - s));
            } else {
                c += 1;
            }
        }
    }
    Some(format!(
        "<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 {0} {0}\" width=\"{1}\" height=\"{1}\" shape-rendering=\"crispEdges\"><rect width=\"100%\" height=\"100%\" fill=\"#fff\"/><path fill=\"#000\" d=\"{2}\"/></svg>",
        n + 2 * quiet,
        size,
        path
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sizes_and_finders() {
        let m = matrix("hello").unwrap();
        assert_eq!(m.len(), 21);
        // finder pattern corners are dark, the separator next to them is light
        assert_eq!(m[0][0], 1);
        assert_eq!(m[0][6], 1);
        assert_eq!(m[7][7], 0);
        assert_eq!(m[13][8], 1); // the dark module (n - 8, 8)
        let big = matrix(&"x".repeat(300)).unwrap();
        assert_eq!(big.len(), 17 + 4 * 13);
        assert!(matrix(&"x".repeat(2000)).is_none());
    }

    #[test]
    fn reed_solomon_known_vector() {
        // "hello world" style check: EC of the classic 1-M example from the QR tutorial (thonky.com)
        let g = gf();
        let data = [32u8, 91, 11, 120, 209, 114, 220, 77, 67, 64, 236, 17, 236, 17, 236, 17];
        let ec = rs_ec(&g, &data, 10);
        assert_eq!(ec, vec![196, 35, 39, 119, 235, 215, 231, 226, 93, 23]);
    }

    #[test]
    fn format_bits_known() {
        // level M, mask 0 -> 101010000010010
        assert_eq!(bch(0, 5, 0x537, 11) ^ 0x5412, 0b101010000010010);
    }
}
