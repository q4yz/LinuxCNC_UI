/*
 * Fast C99 implementation of core.path_merge and core.gcode_converter.
 *
 * Compiled as a shared library (_gcode_fast.so) and loaded via ctypes
 * (core/_gcode_fast.py), which automatically releases the Python GIL.
 * Pure-Python modules remain the reference implementation and automatic
 * fallback when this library is not compiled.
 *
 * Build:
 *   gcc -O3 -shared -fPIC -Wall -Wextra -o _gcode_fast.so _gcode_fast.c -lm
 */

#include <ctype.h>
#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

/* -------------------------------------------------------------------------
 * Constants matching Python modules
 * ------------------------------------------------------------------------- */

#define MAX_LINE 252
#define CUT_AT (MAX_LINE - 3)
#define MAX_OBJECTS 32

#define RATIO_TOLERANCE 0.10
#define E_ROUNDING 2e-4
#define MAX_RUN 64
#define ARC_MIN_RADIUS_MM 1.0
#define ARC_MAX_RADIUS_MM 500.0
#define ARC_MIN_SWEEP_RAD (5.0 * M_PI / 180.0)
#define ARC_MAX_SWEEP_RAD M_PI
#define ARC_RADIUS_MATCH_MM 1e-4

#define RATIO_HYSTERESIS 0.02
#define RATIO_DRIFT_MM 0.005
#define VE_AOUT 0
#define TIMELAPSE_DWELL_S 1.0

#define FILAMENT_AREA (M_PI * (1.75 / 2.0) * (1.75 / 2.0))
#define PURGE_RETRACT_MM 0.5
#define PURGE_RETRACT_F 2100.0
#define PURGE_LIFT_FACTOR 2.0
#define PURGE_LIFT_F 600.0
#define PURGE_MIN_LENGTH 5.0

static const char *A_CLEAR_LINE = "G92.1  ; [added: clears an earlier print's A offset]";
static const char *A_ZERO_LINE = "G92 A0  ; [added: the extruder starts this print at A0 (A is written absolute)]";
static const char *VE_MARKER = "; LINUXCNC_UI_VELOCITY_EXTRUSION";
static const char *OBJECTS_MARKER = "; LINUXCNC_UI_OBJECTS:";
static const char *BOUNDS_MARKER = "; LINUXCNC_UI_BOUNDS:";
static const char *FILAMENT_MARKER = "; LINUXCNC_UI_FILAMENT_MM:";
static const char *PRESTART_MARKER = "; LINUXCNC_UI_PRESTART:";
static const char *PURGE_PLACEHOLDER = "\x01purge:"; /* internal only; never exposed */

/* -------------------------------------------------------------------------
 * Growable byte buffer
 * ------------------------------------------------------------------------- */

typedef struct {
    char *data;
    size_t len;
    size_t cap;
    bool oom;
} Buf;

static void buf_init(Buf *b, size_t initial) {
    b->len = 0;
    b->cap = initial > 0 ? initial : 256;
    b->data = (char *)malloc(b->cap);
    b->oom = (b->data == NULL);
    if (b->data) b->data[0] = '\0';
}

static void buf_free(Buf *b) {
    free(b->data);
    b->data = NULL;
    b->len = b->cap = 0;
}

static bool buf_reserve(Buf *b, size_t extra) {
    if (b->oom) return false;
    if (b->len + extra + 1 <= b->cap) return true;
    size_t ncap = b->cap ? b->cap : 256;
    while (ncap < b->len + extra + 1) {
        if (ncap > ((size_t)-1) / 2) {
            b->oom = true;
            return false;
        }
        ncap *= 2;
    }
    char *ndata = (char *)realloc(b->data, ncap);
    if (!ndata) {
        b->oom = true;
        return false;
    }
    b->data = ndata;
    b->cap = ncap;
    return true;
}

static void buf_append(Buf *b, const char *s, size_t n) {
    if (n == 0 || !buf_reserve(b, n)) return;
    memcpy(b->data + b->len, s, n);
    b->len += n;
    b->data[b->len] = '\0';
}

static void buf_puts(Buf *b, const char *s) {
    buf_append(b, s, strlen(s));
}

static void buf_putc(Buf *b, char c) {
    if (!buf_reserve(b, 1)) return;
    b->data[b->len++] = c;
    b->data[b->len] = '\0';
}

/* -------------------------------------------------------------------------
 * String / UTF-8 / formatting helpers
 * ------------------------------------------------------------------------- */

typedef struct {
    const char *ptr;
    size_t len;
} Str;

static inline bool is_space(unsigned char c) {
    return c == ' ' || c == '\t' || c == '\r' || c == '\n' || c == '\v' || c == '\f';
}

static Str str_trim(Str s) {
    while (s.len > 0 && is_space((unsigned char)s.ptr[0])) {
        s.ptr++;
        s.len--;
    }
    while (s.len > 0 && is_space((unsigned char)s.ptr[s.len - 1])) {
        s.len--;
    }
    return s;
}

static Str str_rtrim(Str s) {
    while (s.len > 0 && is_space((unsigned char)s.ptr[s.len - 1])) {
        s.len--;
    }
    return s;
}

static Str str_ltrim(Str s) {
    while (s.len > 0 && is_space((unsigned char)s.ptr[0])) {
        s.ptr++;
        s.len--;
    }
    return s;
}

static bool str_istarts_with(Str s, const char *prefix) {
    size_t plen = strlen(prefix);
    if (s.len < plen) return false;
    for (size_t i = 0; i < plen; i++) {
        if (toupper((unsigned char)s.ptr[i]) != toupper((unsigned char)prefix[i])) return false;
    }
    return true;
}

static bool str_ieq(Str s, const char *lit) {
    size_t llen = strlen(lit);
    if (s.len != llen) return false;
    for (size_t i = 0; i < llen; i++) {
        if (toupper((unsigned char)s.ptr[i]) != toupper((unsigned char)lit[i])) return false;
    }
    return true;
}

static void split_comment(Str line, Str *code, Str *comment) {
    const char *semi = (const char *)memchr(line.ptr, ';', line.len);
    if (!semi) {
        *code = line;
        comment->ptr = line.ptr + line.len;
        comment->len = 0;
    } else {
        size_t idx = (size_t)(semi - line.ptr);
        code->ptr = line.ptr;
        code->len = idx;
        comment->ptr = semi;
        comment->len = line.len - idx;
    }
}

/* Matches Python's _fmt(value): f"{value:.5f}".rstrip("0").rstrip(".") */
static size_t fmt_num(double v, char *out, size_t out_sz) {
    int n = snprintf(out, out_sz, "%.5f", v);
    if (n <= 0) {
        out[0] = '0';
        out[1] = '\0';
        return 1;
    }
    size_t len = (size_t)n;
    if (len >= out_sz) len = out_sz - 1;
    if (memchr(out, '.', len)) {
        while (len > 0 && out[len - 1] == '0') len--;
        if (len > 0 && out[len - 1] == '.') len--;
    }
    if (len == 0 || (len == 2 && out[0] == '-' && out[1] == '0')) {
        out[0] = '0';
        out[1] = '\0';
        return 1;
    }
    out[len] = '\0';
    return len;
}

static void buf_fmt_num(Buf *b, double v) {
    char tmp[64];
    size_t n = fmt_num(v, tmp, sizeof(tmp));
    buf_append(b, tmp, n);
}

/* Count UTF-8 code points in s[0..len) */
static size_t utf8_char_len(const char *s, size_t len) {
    size_t count = 0;
    for (size_t i = 0; i < len; i++) {
        if (((unsigned char)s[i] & 0xC0) != 0x80) count++;
    }
    return count;
}

/* Byte offset of the n-th UTF-8 code point in s[0..len) */
static size_t utf8_byte_offset(const char *s, size_t len, size_t nchars) {
    size_t count = 0;
    size_t i = 0;
    while (i < len && count < nchars) {
        i++;
        while (i < len && ((unsigned char)s[i] & 0xC0) == 0x80) i++;
        count++;
    }
    return i;
}

/* Append Python-style repr of an ASCII/UTF-8 string (single quotes unless contains ' and no ") */
static void buf_py_repr(Buf *b, Str s) {
    bool has_sq = (memchr(s.ptr, '\'', s.len) != NULL);
    bool has_dq = (memchr(s.ptr, '"', s.len) != NULL);
    char q = (has_sq && !has_dq) ? '"' : '\'';
    buf_putc(b, q);
    for (size_t i = 0; i < s.len; i++) {
        unsigned char c = (unsigned char)s.ptr[i];
        if (c == '\\') {
            buf_puts(b, "\\\\");
        } else if (c == (unsigned char)q) {
            buf_putc(b, '\\');
            buf_putc(b, q);
        } else if (c == '\n') {
            buf_puts(b, "\\n");
        } else if (c == '\r') {
            buf_puts(b, "\\r");
        } else if (c == '\t') {
            buf_puts(b, "\\t");
        } else {
            buf_putc(b, (char)c);
        }
    }
    buf_putc(b, q);
}

static void buf_json_str(Buf *b, Str s) {
    buf_putc(b, '"');
    for (size_t i = 0; i < s.len; i++) {
        unsigned char c = (unsigned char)s.ptr[i];
        if (c == '"' || c == '\\') {
            buf_putc(b, '\\');
            buf_putc(b, (char)c);
        } else if (c == '\n') {
            buf_puts(b, "\\n");
        } else if (c == '\r') {
            buf_puts(b, "\\r");
        } else if (c == '\t') {
            buf_puts(b, "\\t");
        } else if (c < 0x20) {
            char esc[8];
            snprintf(esc, sizeof(esc), "\\u%04x", c);
            buf_puts(b, esc);
        } else {
            buf_putc(b, (char)c);
        }
    }
    buf_putc(b, '"');
}

static void buf_commented(Buf *b, Str code, const char *reason, Str comment) {
    Str t = str_trim(code);
    buf_puts(b, "; ");
    buf_append(b, t.ptr, t.len);
    buf_puts(b, "  ; [");
    buf_puts(b, reason);
    buf_putc(b, ']');
    if (comment.len > 0) {
        buf_putc(b, ' ');
        buf_append(b, comment.ptr, comment.len);
    }
}

/* -------------------------------------------------------------------------
 * G-code word parser matching _WORD = r"([A-Za-z])\s*([-+]?(?:\d+\.?\d*|\.\d+))"
 * ------------------------------------------------------------------------- */

#define MAX_WORDS 64

typedef struct {
    char letter;        /* uppercase A-Z */
    const char *raw;    /* pointer into code */
    size_t raw_len;     /* length of number token */
    size_t word_start;  /* offset of letter in code */
    size_t word_end;    /* offset after number in code */
    double val;
} Word;

/* Parse number at s[pos..len). Returns end offset or 0 if not a number. */
static size_t scan_number(const char *s, size_t len, size_t pos) {
    size_t i = pos;
    if (i < len && (s[i] == '+' || s[i] == '-')) i++;
    size_t digits = 0;
    while (i < len && isdigit((unsigned char)s[i])) {
        i++;
        digits++;
    }
    if (i < len && s[i] == '.') {
        i++;
        size_t frac = 0;
        while (i < len && isdigit((unsigned char)s[i])) {
            i++;
            frac++;
        }
        if (digits == 0 && frac == 0) return 0;
        return i;
    }
    return digits > 0 ? i : 0;
}

static double parse_double_slice(const char *s, size_t len) {
    char tmp[64];
    if (len < sizeof(tmp)) {
        memcpy(tmp, s, len);
        tmp[len] = '\0';
        return strtod(tmp, NULL);
    }
    char *heap = (char *)malloc(len + 1);
    if (!heap) return 0.0;
    memcpy(heap, s, len);
    heap[len] = '\0';
    double v = strtod(heap, NULL);
    free(heap);
    return v;
}

static int parse_words(Str code, Word *out, int max_out, uint32_t *letter_mask) {
    int count = 0;
    uint32_t mask = 0;
    size_t i = 0;
    while (i < code.len) {
        unsigned char c = (unsigned char)code.ptr[i];
        if ((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z')) {
            size_t j = i + 1;
            while (j < code.len && is_space((unsigned char)code.ptr[j])) j++;
            size_t end = scan_number(code.ptr, code.len, j);
            if (end > j) {
                char up = (char)(c >= 'a' ? c - 'a' + 'A' : c);
                mask |= (1u << (up - 'A'));
                if (count < max_out) {
                    out[count].letter = up;
                    out[count].raw = code.ptr + j;
                    out[count].raw_len = end - j;
                    out[count].word_start = i;
                    out[count].word_end = end;
                    out[count].val = parse_double_slice(code.ptr + j, end - j);
                    count++;
                }
                i = end;
                continue;
            }
        }
        i++;
    }
    if (letter_mask) *letter_mask = mask;
    return count;
}

static inline uint32_t lbit(char c) {
    return 1u << (c - 'A');
}

static const Word *last_word(const Word *words, int n, char letter) {
    for (int i = n - 1; i >= 0; i--) {
        if (words[i].letter == letter) return &words[i];
    }
    return NULL;
}

static bool starts_with_word(Str s) {
    if (s.len == 0) return false;
    unsigned char c = (unsigned char)s.ptr[0];
    if (!((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z'))) return false;
    size_t j = 1;
    while (j < s.len && is_space((unsigned char)s.ptr[j])) j++;
    return scan_number(s.ptr, s.len, j) > j;
}

/* Matches _MOVE = r"^\s*(?:N\d+\s*)?G0*[0-3](?![0-9.])" */
static bool is_move_code(Str code) {
    size_t i = 0;
    while (i < code.len && is_space((unsigned char)code.ptr[i])) i++;
    if (i < code.len && (code.ptr[i] == 'N' || code.ptr[i] == 'n')) {
        size_t j = i + 1;
        if (j < code.len && isdigit((unsigned char)code.ptr[j])) {
            while (j < code.len && isdigit((unsigned char)code.ptr[j])) j++;
            while (j < code.len && is_space((unsigned char)code.ptr[j])) j++;
            i = j;
        }
    }
    if (i >= code.len || (code.ptr[i] != 'G' && code.ptr[i] != 'g')) return false;
    i++;
    size_t start = i;
    while (i < code.len && code.ptr[i] == '0') i++;
    if (i < code.len && code.ptr[i] >= '0' && code.ptr[i] <= '3') {
        i++;
    } else if (i == start) {
        return false;
    }
    if (i < code.len && (isdigit((unsigned char)code.ptr[i]) || code.ptr[i] == '.')) return false;
    return true;
}

/* Matches _MODAL_MOVE = r"^\s*(?:N\d+\s*)?[XYZAIJKR]\s*[-+.\d]" */
static bool is_modal_move_code(Str code) {
    size_t i = 0;
    while (i < code.len && is_space((unsigned char)code.ptr[i])) i++;
    if (i < code.len && (code.ptr[i] == 'N' || code.ptr[i] == 'n')) {
        size_t j = i + 1;
        if (j < code.len && isdigit((unsigned char)code.ptr[j])) {
            while (j < code.len && isdigit((unsigned char)code.ptr[j])) j++;
            while (j < code.len && is_space((unsigned char)code.ptr[j])) j++;
            i = j;
        }
    }
    if (i >= code.len) return false;
    char up = (char)toupper((unsigned char)code.ptr[i]);
    if (up != 'X' && up != 'Y' && up != 'Z' && up != 'A' &&
        up != 'I' && up != 'J' && up != 'K' && up != 'R') return false;
    i++;
    while (i < code.len && is_space((unsigned char)code.ptr[i])) i++;
    if (i >= code.len) return false;
    char c = code.ptr[i];
    return c == '-' || c == '+' || c == '.' || isdigit((unsigned char)c);
}

static bool is_move_line(Str line) {
    Str code, comment;
    split_comment(line, &code, &comment);
    return is_move_code(code) || is_modal_move_code(code);
}

/* -------------------------------------------------------------------------
 * Input line splitter (matches Python splitlines() + rstrip("\r"))
 * ------------------------------------------------------------------------- */

typedef struct {
    Str *items;
    size_t count;
    size_t cap;
} LineList;

static bool split_input_lines(const char *text, size_t len, LineList *out) {
    out->count = 0;
    out->cap = len / 24 + 64;
    out->items = (Str *)malloc(out->cap * sizeof(Str));
    if (!out->items) return false;
    size_t i = 0;
    while (i < len) {
        size_t start = i;
        while (i < len && text[i] != '\n' && text[i] != '\r') i++;
        size_t end = i;
        if (i < len) {
            if (text[i] == '\r' && i + 1 < len && text[i + 1] == '\n') i += 2;
            else i += 1;
        }
        while (end > start && text[end - 1] == '\r') end--;
        if (out->count == out->cap) {
            size_t ncap = out->cap * 2;
            Str *ni = (Str *)realloc(out->items, ncap * sizeof(Str));
            if (!ni) {
                free(out->items);
                out->items = NULL;
                return false;
            }
            out->items = ni;
            out->cap = ncap;
        }
        out->items[out->count].ptr = text + start;
        out->items[out->count].len = end - start;
        out->count++;
    }
    return true;
}

/* -------------------------------------------------------------------------
 * Path merge (core.path_merge)
 * ------------------------------------------------------------------------- */

typedef struct {
    bool xyz_relative;
    bool e_relative;
    bool has_motion;
    int motion;
    bool has_x, has_y, has_z;
    double x, y, z;
    double e;
    bool has_feed;
    double feed;
} MergeModal;

typedef struct {
    double start_x, start_y;
    const char *feed_raw;
    size_t feed_len;
    double ratio;
    size_t lines[MAX_RUN];
    double px[MAX_RUN];
    double py[MAX_RUN];
    int count;
    double e_sum;
    double e_end;
    bool has_arc;
    bool arc_cw;
    double arc_i, arc_j;
} MergeRun;

typedef struct {
    uint8_t *dropped;    /* 1 if line i is dropped */
    char **replaced;     /* heap string if line i is replaced, else NULL */
    size_t nlines;
    size_t merged_count;
} MergeOutput;

static void merge_output_free(MergeOutput *mo) {
    if (!mo) return;
    free(mo->dropped);
    if (mo->replaced) {
        for (size_t i = 0; i < mo->nlines; i++) free(mo->replaced[i]);
        free(mo->replaced);
    }
    mo->dropped = NULL;
    mo->replaced = NULL;
    mo->nlines = 0;
    mo->merged_count = 0;
}

static bool merge_fits(const MergeRun *run, double ex, double ey, double tol) {
    double dx = ex - run->start_x;
    double dy = ey - run->start_y;
    double len_sq = dx * dx + dy * dy;
    double last_t = 0.0;
    for (int i = 0; i < run->count; i++) {
        double px = run->px[i], py = run->py[i];
        double dist, t;
        if (len_sq <= 0.0) {
            dist = hypot(px - run->start_x, py - run->start_y);
            t = 0.0;
        } else {
            t = ((px - run->start_x) * dx + (py - run->start_y) * dy) / len_sq;
            double tc = t < 0.0 ? 0.0 : (t > 1.0 ? 1.0 : t);
            dist = hypot(px - (run->start_x + tc * dx), py - (run->start_y + tc * dy));
        }
        if (dist > tol || t <= last_t || t >= 1.0) return false;
        last_t = t;
    }
    return true;
}

static double fmt_roundtrip(double v) {
    char tmp[64];
    fmt_num(v, tmp, sizeof(tmp));
    return strtod(tmp, NULL);
}

static bool merge_fit_arc(const MergeRun *run, double ex, double ey, double tol,
                          bool *out_cw, double *out_i, double *out_j) {
    int npts = run->count + 2;
    if (npts < 4) return false;
    double ax = run->start_x, ay = run->start_y;
    int mid = npts / 2;
    double bx = (mid == 0) ? ax : (mid <= run->count ? run->px[mid - 1] : ex);
    double by = (mid == 0) ? ay : (mid <= run->count ? run->py[mid - 1] : ey);
    double cx = ex, cy = ey;

    double denom = 2.0 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by));
    if (fabs(denom) < 1e-9) return false;
    double a2 = ax * ax + ay * ay;
    double b2 = bx * bx + by * by;
    double c2 = cx * cx + cy * cy;
    double ox = (a2 * (by - cy) + b2 * (cy - ay) + c2 * (ay - by)) / denom;
    double oy = (a2 * (cx - bx) + b2 * (ax - cx) + c2 * (bx - ax)) / denom;
    double radius = hypot(ax - ox, ay - oy);
    if (radius < ARC_MIN_RADIUS_MM || radius > ARC_MAX_RADIUS_MM) return false;

    bool cw = denom < 0.0;
    double prev_ang = atan2(ay - oy, ax - ox);
    double total_sweep = 0.0;
    const double two_pi = 2.0 * M_PI;
    const double half_pi = M_PI / 2.0;

    for (int k = 1; k < npts; k++) {
        double px = (k <= run->count) ? run->px[k - 1] : ex;
        double py = (k <= run->count) ? run->py[k - 1] : ey;
        if (fabs(hypot(px - ox, py - oy) - radius) > tol) return false;
        double ang = atan2(py - oy, px - ox);
        double step = cw ? fmod(prev_ang - ang, two_pi) : fmod(ang - prev_ang, two_pi);
        if (step < 0.0) step += two_pi;
        if (step <= 1e-9 || step >= half_pi) return false;
        total_sweep += step;
        prev_ang = ang;
    }
    if (total_sweep < ARC_MIN_SWEEP_RAD || total_sweep > ARC_MAX_SWEEP_RAD) return false;

    double sx_f = fmt_roundtrip(ax);
    double sy_f = fmt_roundtrip(ay);
    double ex_f = fmt_roundtrip(cx);
    double ey_f = fmt_roundtrip(cy);
    double i_f = fmt_roundtrip(ox - sx_f);
    double j_f = fmt_roundtrip(oy - sy_f);
    double r_start = hypot(i_f, j_f);
    double r_end = hypot(ex_f - (sx_f + i_f), ey_f - (sy_f + j_f));
    if (r_start <= 0.0 || fabs(r_start - r_end) > ARC_RADIUS_MATCH_MM) return false;

    *out_cw = cw;
    *out_i = i_f;
    *out_j = j_f;
    return true;
}

static bool starts_with_g03(Str line) {
    size_t i = 0;
    while (i < line.len && is_space((unsigned char)line.ptr[i])) i++;
    if (i >= line.len || (line.ptr[i] != 'G' && line.ptr[i] != 'g')) return false;
    i++;
    size_t start = i;
    while (i < line.len && line.ptr[i] == '0') i++;
    if (i < line.len && line.ptr[i] >= '0' && line.ptr[i] <= '3') {
        i++;
    } else if (i == start) {
        return false;
    }
    if (i < line.len && (isalnum((unsigned char)line.ptr[i]) || line.ptr[i] == '_')) return false;
    return true;
}

static void merge_flush(MergeRun *run, bool *has_run, bool *emitted_arc,
                        const MergeModal *modal, const LineList *lines, MergeOutput *mo) {
    if (!*has_run) return;
    if (run->count >= 2) {
        double end_x = run->px[run->count - 1];
        double end_y = run->py[run->count - 1];
        double e = modal->e_relative ? run->e_sum : run->e_end;
        Buf b;
        buf_init(&b, 96);
        if (run->has_arc) {
            buf_puts(&b, run->arc_cw ? "G2 X" : "G3 X");
            buf_fmt_num(&b, end_x);
            buf_puts(&b, " Y");
            buf_fmt_num(&b, end_y);
            buf_puts(&b, " I");
            buf_fmt_num(&b, run->arc_i);
            buf_puts(&b, " J");
            buf_fmt_num(&b, run->arc_j);
            buf_puts(&b, " E");
            buf_fmt_num(&b, e);
            *emitted_arc = true;
        } else {
            buf_puts(&b, "G1 X");
            buf_fmt_num(&b, end_x);
            buf_puts(&b, " Y");
            buf_fmt_num(&b, end_y);
            buf_puts(&b, " E");
            buf_fmt_num(&b, e);
            *emitted_arc = false;
        }
        if (run->feed_raw) {
            buf_puts(&b, " F");
            buf_append(&b, run->feed_raw, run->feed_len);
        }
        size_t last_idx = run->lines[run->count - 1];
        free(mo->replaced[last_idx]);
        mo->replaced[last_idx] = b.data; /* transfer ownership */
        for (int k = 0; k < run->count - 1; k++) {
            size_t di = run->lines[k];
            if (!mo->dropped[di]) {
                mo->dropped[di] = 1;
                mo->merged_count++;
            }
        }
    } else if (run->count == 1 && *emitted_arc) {
        size_t idx = run->lines[0];
        Str line_raw = lines->items[idx];
        if (!starts_with_g03(line_raw)) {
            Str lt = str_ltrim(line_raw);
            Buf b;
            buf_init(&b, lt.len + 4);
            buf_puts(&b, "G1 ");
            buf_append(&b, lt.ptr, lt.len);
            free(mo->replaced[idx]);
            mo->replaced[idx] = b.data;
        }
        *emitted_arc = false;
    }
    *has_run = false;
}

static void merge_track(const Word *words, int nwords, uint32_t mask, MergeModal *modal) {
    bool has_g = (mask & lbit('G')) != 0;
    bool has_m = (mask & lbit('M')) != 0;
    bool has_g92 = false, has_g28 = false, has_g03 = false;

    if (has_m) {
        for (int i = 0; i < nwords; i++) {
            if (words[i].letter == 'M') {
                if (words[i].val == 82.0) modal->e_relative = false;
                else if (words[i].val == 83.0) modal->e_relative = true;
            }
        }
    }
    if (has_g) {
        for (int i = 0; i < nwords; i++) {
            if (words[i].letter == 'G') {
                double g = words[i].val;
                if (g == 90.0) { modal->xyz_relative = false; modal->e_relative = false; }
                else if (g == 91.0) { modal->xyz_relative = true; modal->e_relative = true; }
                else if (g == 0.0 || g == 1.0 || g == 2.0 || g == 3.0) {
                    modal->has_motion = true;
                    modal->motion = (int)g;
                    has_g03 = true;
                } else if (g == 92.0) has_g92 = true;
                else if (g == 28.0) has_g28 = true;
            }
        }
    }
    if (has_g92) {
        const Word *w;
        if ((w = last_word(words, nwords, 'X'))) { modal->has_x = true; modal->x = w->val; }
        if ((w = last_word(words, nwords, 'Y'))) { modal->has_y = true; modal->y = w->val; }
        if ((w = last_word(words, nwords, 'Z'))) { modal->has_z = true; modal->z = w->val; }
        if ((w = last_word(words, nwords, 'E'))) { modal->e = w->val; }
        return;
    }
    if (has_g28) {
        modal->has_x = modal->has_y = modal->has_z = false;
        return;
    }
    if (mask & lbit('F')) {
        const Word *w = last_word(words, nwords, 'F');
        if (w) { modal->has_feed = true; modal->feed = w->val; }
    }
    bool moving = has_g03 || (!has_g && !has_m);
    if (!moving) return;

    if (mask & lbit('X')) {
        const Word *w = last_word(words, nwords, 'X');
        if (modal->xyz_relative) { if (modal->has_x) modal->x += w->val; }
        else { modal->has_x = true; modal->x = w->val; }
    }
    if (mask & lbit('Y')) {
        const Word *w = last_word(words, nwords, 'Y');
        if (modal->xyz_relative) { if (modal->has_y) modal->y += w->val; }
        else { modal->has_y = true; modal->y = w->val; }
    }
    if (mask & lbit('Z')) {
        const Word *w = last_word(words, nwords, 'Z');
        if (modal->xyz_relative) { if (modal->has_z) modal->z += w->val; }
        else { modal->has_z = true; modal->z = w->val; }
    }
    if (mask & lbit('E')) {
        const Word *w = last_word(words, nwords, 'E');
        modal->e = modal->e_relative ? (modal->e + w->val) : w->val;
    }
}

static bool run_merge_short_moves(const LineList *lines, double tolerance, MergeOutput *mo) {
    mo->nlines = lines->count;
    mo->merged_count = 0;
    mo->dropped = (uint8_t *)calloc(lines->count ? lines->count : 1, 1);
    mo->replaced = (char **)calloc(lines->count ? lines->count : 1, sizeof(char *));
    if (!mo->dropped || !mo->replaced) {
        merge_output_free(mo);
        return false;
    }

    MergeModal modal;
    memset(&modal, 0, sizeof(modal));
    MergeRun run;
    bool has_run = false;
    bool emitted_arc = false;
    const uint32_t allowed_mask = lbit('G') | lbit('X') | lbit('Y') | lbit('E') | lbit('F');
    const uint32_t xy_mask = lbit('X') | lbit('Y');
    const uint32_t xyz_mask = lbit('X') | lbit('Y') | lbit('Z');

    Word words[MAX_WORDS];

    for (size_t idx = 0; idx < lines->count; idx++) {
        Str raw = lines->items[idx];
        Str code, comment;
        split_comment(raw, &code, &comment);
        uint32_t mask = 0;
        int nwords = parse_words(code, words, MAX_WORDS, &mask);
        if (nwords == 0) {
            if (comment.len > 0 || str_trim(raw).len > 0) {
                merge_flush(&run, &has_run, &emitted_arc, &modal, lines, mo);
            }
            continue;
        }

        /* Check _printing_move inline */
        bool is_candidate = false;
        double cx = 0, cy = 0, de = 0, length = 0;
        const Word *fw = NULL;

        bool has_g = (mask & lbit('G')) != 0;
        bool is_g1 = false;
        if (!has_g) {
            is_g1 = modal.has_motion && modal.motion == 1;
        } else {
            int gcnt = 0;
            double gval = -1.0;
            for (int i = 0; i < nwords; i++) {
                if (words[i].letter == 'G') { gcnt++; gval = words[i].val; }
            }
            is_g1 = (gcnt == 1 && gval == 1.0);
        }

        /* Popcount of mask equals nwords <=> no repeated letters */
        int unique_letters = __builtin_popcount(mask);
        Str comment_body = comment.len > 0 ? (Str){comment.ptr + 1, comment.len - 1} : comment;

        if (is_g1 &&
            str_trim(comment_body).len == 0 &&
            !modal.xyz_relative &&
            (mask & ~allowed_mask) == 0 &&
            (mask & lbit('E')) != 0 &&
            (mask & xy_mask) != 0 &&
            nwords == unique_letters &&
            modal.has_x && modal.has_y) {

            bool feed_ok = true;
            if (mask & lbit('F')) {
                fw = last_word(words, nwords, 'F');
                if (has_run && (!modal.has_feed || fw->val != modal.feed)) {
                    feed_ok = false;
                }
            }
            if (feed_ok) {
                const Word *xw = (mask & lbit('X')) ? last_word(words, nwords, 'X') : NULL;
                const Word *yw = (mask & lbit('Y')) ? last_word(words, nwords, 'Y') : NULL;
                const Word *ew = last_word(words, nwords, 'E');
                cx = xw ? xw->val : modal.x;
                cy = yw ? yw->val : modal.y;
                double e = ew->val;
                de = modal.e_relative ? e : (e - modal.e);
                length = hypot(cx - modal.x, cy - modal.y);
                if (de > 0.0 && length > 1e-6) {
                    is_candidate = true;
                }
            }
        }

        if (!is_candidate) {
            merge_flush(&run, &has_run, &emitted_arc, &modal, lines, mo);
            if (emitted_arc && (has_g || (mask & xyz_mask))) {
                if (!has_g && modal.has_motion && modal.motion == 1) {
                    Str lt = str_ltrim(raw);
                    Buf b;
                    buf_init(&b, lt.len + 4);
                    buf_puts(&b, "G1 ");
                    buf_append(&b, lt.ptr, lt.len);
                    free(mo->replaced[idx]);
                    mo->replaced[idx] = b.data;
                }
                emitted_arc = false;
            }
            merge_track(words, nwords, mask, &modal);
            continue;
        }

        if (has_run) {
            bool ratio_ok = (run.count < MAX_RUN) &&
                            (fabs(de - run.ratio * length) <= RATIO_TOLERANCE * run.ratio * length + E_ROUNDING);
            bool arc_cw = false;
            double arc_i = 0.0, arc_j = 0.0;
            if (ratio_ok && merge_fits(&run, cx, cy, tolerance)) {
                run.has_arc = false;
            } else if (ratio_ok && merge_fit_arc(&run, cx, cy, tolerance, &arc_cw, &arc_i, &arc_j)) {
                run.has_arc = true;
                run.arc_cw = arc_cw;
                run.arc_i = arc_i;
                run.arc_j = arc_j;
            } else {
                merge_flush(&run, &has_run, &emitted_arc, &modal, lines, mo);
            }
        }
        if (!has_run && modal.has_x && modal.has_y) {
            has_run = true;
            run.start_x = modal.x;
            run.start_y = modal.y;
            run.feed_raw = fw ? fw->raw : NULL;
            run.feed_len = fw ? fw->raw_len : 0;
            run.ratio = de / length;
            run.count = 0;
            run.e_sum = 0.0;
            run.e_end = 0.0;
            run.has_arc = false;
        }
        if (has_run) {
            run.lines[run.count] = idx;
            run.px[run.count] = cx;
            run.py[run.count] = cy;
            run.count++;
            run.e_sum += de;
        }
        merge_track(words, nwords, mask, &modal);
        if (has_run) {
            run.e_end = modal.e;
        }
    }
    merge_flush(&run, &has_run, &emitted_arc, &modal, lines, mo);
    return true;
}

/* -------------------------------------------------------------------------
 * Converter state and helpers
 * ------------------------------------------------------------------------- */

typedef struct {
    bool has_retraction;
    double retract_length;
    double retract_speed;
    double unretract_extra_length;
    double unretract_speed;

    bool has_purge;
    double purge_height;
    double purge_margin;
    double purge_amount;
    double flow_rate;
    double tip_distance;

    bool has_bed;
    double bed_x0, bed_y0, bed_x1, bed_y1;

    const char **macros;   /* lowercase */
    int n_macros;
    const char **leds;     /* lowercase */
    int n_leds;
    int part_fans;         /* -1 means None */
    int tool_slots;        /* -1 means None */
    bool velocity_extrusion;
    bool merge_moves;
    double merge_tolerance;
} ConvertOpts;

typedef struct {
    char *source;
    double a_total;
    bool xyz_relative;
    bool ve;
    double ve_q;
    bool has_feed;
    double feed;
    int motion;
} PurgePoint;

typedef struct {
    bool xyz_relative;
    bool e_relative;
    double e_position;
    double a_total;
    bool has_end;
    bool printing;
    double bed;
    /* prestart flags: home=0, tilt=1, level=2, mesh=3, adaptive_mesh=4 */
    bool prestart[5];
    bool has_prestart;

    bool retracted;
    bool has_feed;
    double feed;
    bool uses_m600;

    char *objects[MAX_OBJECTS];
    int n_objects;

    bool has_x, has_y, has_z;
    double x, y, z;

    bool ve;
    double ve_q;
    double ve_drift;
    int motion;
    bool a_used;

    bool has_bounds;
    double bounds[4];
    double filament;

    PurgePoint *purges;
    int n_purges;
    int cap_purges;
} ConvState;

typedef struct {
    char **items;
    size_t count;
    size_t cap;
} OutLines;

static void out_lines_init(OutLines *ol, size_t cap) {
    ol->count = 0;
    ol->cap = cap > 0 ? cap : 256;
    ol->items = (char **)malloc(ol->cap * sizeof(char *));
}

static void out_lines_free(OutLines *ol) {
    for (size_t i = 0; i < ol->count; i++) free(ol->items[i]);
    free(ol->items);
    ol->items = NULL;
    ol->count = ol->cap = 0;
}

static void out_lines_push_owned(OutLines *ol, char *s) {
    if (ol->count == ol->cap) {
        ol->cap *= 2;
        ol->items = (char **)realloc(ol->items, ol->cap * sizeof(char *));
    }
    ol->items[ol->count++] = s;
}

static void out_lines_push_copy(OutLines *ol, const char *s, size_t len) {
    char *cp = (char *)malloc(len + 1);
    memcpy(cp, s, len);
    cp[len] = '\0';
    out_lines_push_owned(ol, cp);
}

static void add_note(Buf *notes, size_t line_no, const char *msg) {
    if (notes->len > 0) buf_putc(notes, '\n');
    if (line_no > 0) {
        char pfx[32];
        snprintf(pfx, sizeof(pfx), "line %zu: ", line_no);
        buf_puts(notes, pfx);
    }
    buf_puts(notes, msg);
}

static bool is_macro(const ConvertOpts *opts, Str name) {
    for (int i = 0; i < opts->n_macros; i++) {
        if (str_ieq(name, opts->macros[i])) return true;
    }
    return false;
}

static int find_led(const ConvertOpts *opts, Str name) {
    for (int i = 0; i < opts->n_leds; i++) {
        if (str_ieq(name, opts->leds[i])) return i;
    }
    return -1;
}

static void grow_bounds(ConvState *st, double x, double y) {
    if (!st->has_bounds) {
        st->has_bounds = true;
        st->bounds[0] = st->bounds[2] = x;
        st->bounds[1] = st->bounds[3] = y;
    } else {
        if (x < st->bounds[0]) st->bounds[0] = x;
        if (y < st->bounds[1]) st->bounds[1] = y;
        if (x > st->bounds[2]) st->bounds[2] = x;
        if (y > st->bounds[3]) st->bounds[3] = y;
    }
}

static bool is_linuxcnc_mcode(int m) {
    switch (m) {
        case 0: case 1: case 2: case 3: case 4: case 5: case 6: case 7: case 8: case 9:
        case 19: case 30: case 48: case 49: case 50: case 51: case 52: case 53:
        case 60: case 61: case 62: case 63: case 64: case 65: case 66: case 67: case 68:
            return true;
        default:
            return false;
    }
}

static bool is_remapped_mcode(int m) {
    return m == 104 || m == 109 || m == 140 || m == 190 || m == 106 || m == 107;
}

static void buf_ve_line(Buf *b, double q, const char *why) {
    char pfx[32];
    snprintf(pfx, sizeof(pfx), "M67 E%d Q", VE_AOUT);
    buf_puts(b, pfx);
    buf_fmt_num(b, q);
    buf_puts(b, "  ; [velocity extrusion: ");
    buf_puts(b, why);
    buf_putc(b, ']');
}

static void buf_ve_zero(Buf *b, ConvState *st) {
    if (!st->ve || st->ve_q == 0.0) return;
    st->ve_q = 0.0;
    buf_ve_line(b, 0.0, "no extrusion");
    buf_putc(b, '\n');
}

/* -------------------------------------------------------------------------
 * Object marker detection (matches core.gcode_headers._object_marker)
 * ------------------------------------------------------------------------- */

enum { OBJ_NONE = 0, OBJ_START, OBJ_END, OBJ_DEFINE, OBJ_BOUNDARY };

static int detect_object_marker(Str raw, Str code_in, Str *obj_name, char numbuf[32]) {
    obj_name->ptr = NULL;
    obj_name->len = 0;
    Str code = str_trim(code_in);
    if (code.len > 0 && (code.ptr[0] == 'G' || code.ptr[0] == 'g')) {
        return OBJ_NONE;
    }
    if (code.len > 0) {
        if (str_istarts_with(code, "EXCLUDE_OBJECT_START")) {
            /* Search for NAME=\S+ case-insensitively */
            for (size_t i = 0; i + 4 < code.len; i++) {
                if (str_istarts_with((Str){code.ptr + i, code.len - i}, "NAME")) {
                    size_t j = i + 4;
                    while (j < code.len && is_space((unsigned char)code.ptr[j])) j++;
                    if (j < code.len && code.ptr[j] == '=') {
                        j++;
                        while (j < code.len && is_space((unsigned char)code.ptr[j])) j++;
                        size_t start = j;
                        while (j < code.len && !is_space((unsigned char)code.ptr[j])) j++;
                        if (j > start) {
                            obj_name->ptr = code.ptr + start;
                            obj_name->len = j - start;
                            return OBJ_START;
                        }
                    }
                }
            }
            return OBJ_DEFINE;
        }
        if (str_istarts_with(code, "EXCLUDE_OBJECT_END")) return OBJ_END;
        if (str_istarts_with(code, "EXCLUDE_OBJECT")) return OBJ_DEFINE;

        /* ^M0*486\b */
        if (code.ptr[0] == 'M' || code.ptr[0] == 'm') {
            size_t j = 1;
            while (j < code.len && code.ptr[j] == '0') j++;
            if (j + 3 <= code.len && memcmp(code.ptr + j, "486", 3) == 0 &&
                (j + 3 == code.len || (!isalnum((unsigned char)code.ptr[j + 3]) && code.ptr[j + 3] != '_'))) {
                Word w[MAX_WORDS];
                uint32_t mask = 0;
                int nw = parse_words(code, w, MAX_WORDS, &mask);
                const Word *sw = last_word(w, nw, 'S');
                if (sw) {
                    int num = (int)sw->val;
                    if (num < 0) return OBJ_END;
                    int n = snprintf(numbuf, 32, "%d", num);
                    obj_name->ptr = numbuf;
                    obj_name->len = (size_t)n;
                    return OBJ_START;
                }
                return OBJ_DEFINE;
            }
        }
        /* First token in ("M2", "M02", "M30") */
        size_t sp = 0;
        while (sp < code.len && !is_space((unsigned char)code.ptr[sp])) sp++;
        Str first = {code.ptr, sp};
        if (str_ieq(first, "M2") || str_ieq(first, "M02") || str_ieq(first, "M30")) {
            return OBJ_BOUNDARY;
        }
        return OBJ_NONE;
    }

    /* Comment-only line */
    Str t = str_ltrim(raw);
    if (t.len == 0 || t.ptr[0] != ';') return OBJ_NONE;
    t.ptr++;
    t.len--;
    t = str_ltrim(t);

    if (str_istarts_with(t, "stop printing object")) return OBJ_END;
    if (str_istarts_with(t, "MESH:NONMESH")) {
        Str rest = str_trim((Str){t.ptr + 12, t.len - 12});
        if (rest.len == 0) return OBJ_END;
    }
    /* _OBJECT_START_COMMENTS */
    Str cand = {NULL, 0};
    if (str_istarts_with(t, "printing object") && t.len > 15 && is_space((unsigned char)t.ptr[15])) {
        cand = str_trim((Str){t.ptr + 15, t.len - 15});
    } else if (str_istarts_with(t, "OBJECT_ID:")) {
        Str r = str_ltrim((Str){t.ptr + 10, t.len - 10});
        size_t k = 0;
        while (k < r.len && !is_space((unsigned char)r.ptr[k])) k++;
        cand = (Str){r.ptr, k};
    } else if (str_istarts_with(t, "MESH:")) {
        cand = str_trim((Str){t.ptr + 5, t.len - 5});
    }
    if (cand.len > 0) {
        /* Strip trailing \s+id:\s*\d+.*$ */
        for (size_t i = 0; i + 3 < cand.len; i++) {
            if (is_space((unsigned char)cand.ptr[i])) {
                size_t j = i;
                while (j < cand.len && is_space((unsigned char)cand.ptr[j])) j++;
                if (j + 3 <= cand.len &&
                    (cand.ptr[j] == 'i' || cand.ptr[j] == 'I') &&
                    (cand.ptr[j + 1] == 'd' || cand.ptr[j + 1] == 'D') &&
                    cand.ptr[j + 2] == ':') {
                    size_t k = j + 3;
                    while (k < cand.len && is_space((unsigned char)cand.ptr[k])) k++;
                    if (k < cand.len && isdigit((unsigned char)cand.ptr[k])) {
                        Str stripped = str_trim((Str){cand.ptr, i});
                        if (stripped.len > 0) cand = stripped;
                        break;
                    }
                }
            }
        }
        *obj_name = cand;
        return OBJ_START;
    }

    if (str_istarts_with(t, "LAYER_CHANGE") ||
        str_istarts_with(t, "CHANGE_LAYER") ||
        str_istarts_with(t, "LAYER:") ||
        str_istarts_with(t, "MACHINE_END_GCODE_START") ||
        str_istarts_with(t, "EXECUTABLE_BLOCK_END") ||
        str_istarts_with(t, "END_PRINT") ||
        str_istarts_with(t, "End of Gcode")) {
        return OBJ_BOUNDARY;
    }
    return OBJ_NONE;
}

/* -------------------------------------------------------------------------
 * Extrusion & velocity extrusion (core.gcode_extrusion)
 * ------------------------------------------------------------------------- */

static bool calc_path_length(const Word *words, int nwords, uint32_t mask,
                             const ConvState *st, int motion, double *out_len) {
    bool has_x = (mask & lbit('X')) != 0;
    bool has_y = (mask & lbit('Y')) != 0;
    bool has_z = (mask & lbit('Z')) != 0;
    double sx, sy, sz;
    if (st->xyz_relative) {
        sx = sy = sz = 0.0;
    } else {
        if (!st->has_x || !st->has_y) {
            if (has_x || has_y || motion == 2 || motion == 3) return false;
        }
        sx = st->has_x ? st->x : 0.0;
        sy = st->has_y ? st->y : 0.0;
        sz = st->has_z ? st->z : 0.0;
        if (has_z && !st->has_z) return false;
    }
    double vx = has_x ? last_word(words, nwords, 'X')->val : 0.0;
    double vy = has_y ? last_word(words, nwords, 'Y')->val : 0.0;
    double vz = has_z ? last_word(words, nwords, 'Z')->val : 0.0;

    double ex = (st->xyz_relative && has_x) ? (sx + vx) : (has_x ? vx : sx);
    double ey = (st->xyz_relative && has_y) ? (sy + vy) : (has_y ? vy : sy);
    double ez = (st->xyz_relative && has_z) ? (sz + vz) : (has_z ? vz : sz);
    double dz = ez - sz;

    if (motion != 2 && motion != 3) {
        double dx = ex - sx, dy = ey - sy;
        *out_len = sqrt(dx * dx + dy * dy + dz * dz);
        return true;
    }
    if (mask & lbit('R')) {
        double r = last_word(words, nwords, 'R')->val;
        double chord = hypot(ex - sx, ey - sy);
        if (chord <= 0.0 || fabs(r) * 2.0 < chord - 1e-9) return false;
        double arg = chord / (2.0 * fabs(r));
        if (arg > 1.0) arg = 1.0;
        double half = asin(arg);
        double sweep = (r > 0.0) ? (2.0 * half) : (2.0 * M_PI - 2.0 * half);
        *out_len = hypot(fabs(r) * sweep, dz);
        return true;
    }
    double vi = (mask & lbit('I')) ? last_word(words, nwords, 'I')->val : 0.0;
    double vj = (mask & lbit('J')) ? last_word(words, nwords, 'J')->val : 0.0;
    double cx = sx + vi, cy = sy + vj;
    double r = hypot(sx - cx, sy - cy);
    if (r <= 0.0) return false;
    double a0 = atan2(sy - cy, sx - cx);
    double a1 = atan2(ey - cy, ex - cx);
    double sweep = (motion == 2) ? (a0 - a1) : (a1 - a0);
    double two_pi = 2.0 * M_PI;
    sweep = fmod(sweep, two_pi);
    if (sweep < 0.0) sweep += two_pi;
    if (sweep <= 1e-12) sweep = two_pi;
    *out_len = hypot(r * sweep, dz);
    return true;
}

static bool find_first_e_word(Str code, size_t *start, size_t *end) {
    for (size_t i = 0; i < code.len; i++) {
        if (code.ptr[i] == 'E' || code.ptr[i] == 'e') {
            size_t j = i + 1;
            while (j < code.len && is_space((unsigned char)code.ptr[j])) j++;
            size_t e = scan_number(code.ptr, code.len, j);
            if (e > j) {
                *start = i;
                *end = e;
                return true;
            }
        }
    }
    return false;
}

static bool do_ve_extrude(Str code, const Word *words, int nwords, uint32_t mask,
                          ConvState *st, Str comment, double delta, Buf *out) {
    int motion = st->motion;
    if (mask & lbit('G')) {
        for (int i = 0; i < nwords; i++) {
            if (words[i].letter == 'G' &&
                (words[i].val == 0.0 || words[i].val == 1.0 || words[i].val == 2.0 || words[i].val == 3.0)) {
                motion = (int)words[i].val;
                break;
            }
        }
    }
    bool has_xyz = (mask & (lbit('X') | lbit('Y') | lbit('Z'))) != 0;
    bool has_arc_word = (motion == 2 || motion == 3) && (mask & (lbit('I') | lbit('J') | lbit('R'))) != 0;
    if (!has_xyz && !has_arc_word) return false;

    double length = 0.0;
    int path_motion = (motion == 2) ? 2 : (motion == 3 ? 3 : 1);
    if (!calc_path_length(words, nwords, mask, st, path_motion, &length) || length <= 1e-9) {
        return false;
    }

    if (delta > 0.0) st->filament += delta;
    if (delta > 0.0 && (mask & (lbit('X') | lbit('Y')))) {
        st->printing = true;
        if (!st->xyz_relative && st->has_x && st->has_y) {
            grow_bounds(st, st->x, st->y);
            const Word *xw = (mask & lbit('X')) ? last_word(words, nwords, 'X') : NULL;
            const Word *yw = (mask & lbit('Y')) ? last_word(words, nwords, 'Y') : NULL;
            grow_bounds(st, xw ? xw->val : st->x, yw ? yw->val : st->y);
        }
    }

    double ratio = rint((delta / length) * 1e6) / 1e6;
    if (ratio == -0.0) ratio = 0.0;
    if (ratio != st->ve_q) {
        bool within_hyst = (st->ve_q != 0.0 && ratio != 0.0 &&
                            ((ratio > 0.0) == (st->ve_q > 0.0)) &&
                            fabs(st->ve_q - ratio) <= RATIO_HYSTERESIS * fabs(ratio));
        double drift = st->ve_drift + (st->ve_q - ratio) * length;
        if (within_hyst && fabs(drift) <= RATIO_DRIFT_MM) {
            st->ve_drift = drift;
        } else {
            if (within_hyst && st->ve_drift != 0.0) {
                double max_adj = RATIO_HYSTERESIS * fabs(ratio);
                double adj = -st->ve_drift / length;
                if (adj < -max_adj) adj = -max_adj;
                if (adj > max_adj) adj = max_adj;
                double adjusted = rint((ratio + adj) * 1e6) / 1e6;
                if (adjusted == -0.0) adjusted = 0.0;
                if (adjusted != 0.0 && ((adjusted > 0.0) == (ratio > 0.0))) {
                    st->ve_drift += (adjusted - ratio) * length;
                    ratio = adjusted;
                }
            }
            st->ve_q = ratio;
            buf_ve_line(out, ratio, "mm filament per mm");
            buf_putc(out, '\n');
        }
    }

    /* Remove first E word, collapse runs of 2+ spaces to 1 space, strip */
    size_t es = 0, ee = 0;
    bool found_e = find_first_e_word(code, &es, &ee);
    Buf tmp;
    buf_init(&tmp, code.len + 4);
    if (found_e) {
        buf_append(&tmp, code.ptr, es);
        buf_append(&tmp, code.ptr + ee, code.len - ee);
    } else {
        buf_append(&tmp, code.ptr, code.len);
    }
    /* Collapse whitespace runs >= 2 and strip */
    Buf move;
    buf_init(&move, tmp.len + 4);
    bool in_ws = false;
    for (size_t i = 0; i < tmp.len; i++) {
        if (is_space((unsigned char)tmp.data[i])) {
            if (!in_ws && move.len > 0) {
                buf_putc(&move, ' ');
                in_ws = true;
            }
        } else {
            buf_putc(&move, tmp.data[i]);
            in_ws = false;
        }
    }
    while (move.len > 0 && move.data[move.len - 1] == ' ') move.data[--move.len] = '\0';
    buf_free(&tmp);

    if (motion == 0) {
        /* Replace first \bG0*0(?![0-9.]) with G1 */
        for (size_t i = 0; i < move.len; i++) {
            bool word_start = (i == 0) || !(isalnum((unsigned char)move.data[i - 1]) || move.data[i - 1] == '_');
            if (word_start && (move.data[i] == 'G' || move.data[i] == 'g')) {
                size_t j = i + 1;
                size_t zstart = j;
                while (j < move.len && move.data[j] == '0') j++;
                if (j > zstart && (j == move.len || (!isdigit((unsigned char)move.data[j]) && move.data[j] != '.'))) {
                    buf_append(out, move.data, i);
                    buf_puts(out, "G1");
                    buf_append(out, move.data + j, move.len - j);
                    goto done_move;
                }
            }
        }
    }
    buf_append(out, move.data, move.len);
done_move:
    buf_free(&move);
    if (comment.len > 0) {
        buf_puts(out, "  ");
        buf_append(out, comment.ptr, comment.len);
    }
    return true;
}

static void do_extrude(Str code, const Word *words, int nwords, uint32_t mask,
                       ConvState *st, Str comment, Buf *out) {
    double e = last_word(words, nwords, 'E')->val;
    double delta = st->e_relative ? e : (e - st->e_position);
    st->e_position = st->e_relative ? (st->e_position + delta) : e;

    if (st->ve) {
        if (do_ve_extrude(code, words, nwords, mask, st, comment, delta, out)) return;
        buf_ve_zero(out, st);
    }

    st->a_total += delta;
    st->a_used = true;
    if (delta > 0.0 && (mask & (lbit('X') | lbit('Y') | lbit('Z')))) {
        st->filament += delta;
    }
    if (delta > 0.0 && (mask & (lbit('X') | lbit('Y')))) {
        st->printing = true;
        if (!st->xyz_relative && st->has_x && st->has_y) {
            grow_bounds(st, st->x, st->y);
            const Word *xw = (mask & lbit('X')) ? last_word(words, nwords, 'X') : NULL;
            const Word *yw = (mask & lbit('Y')) ? last_word(words, nwords, 'Y') : NULL;
            grow_bounds(st, xw ? xw->val : st->x, yw ? yw->val : st->y);
        }
    }

    double a = st->xyz_relative ? delta : st->a_total;
    size_t es = 0, ee = 0;
    Buf conv;
    buf_init(&conv, code.len + 24);
    if (find_first_e_word(code, &es, &ee)) {
        buf_append(&conv, code.ptr, es);
        buf_putc(&conv, 'A');
        buf_fmt_num(&conv, a);
        buf_append(&conv, code.ptr + ee, code.len - ee);
    } else {
        buf_append(&conv, code.ptr, code.len);
    }
    while (conv.len > 0 && is_space((unsigned char)conv.data[conv.len - 1])) {
        conv.data[--conv.len] = '\0';
    }
    buf_append(out, conv.data, conv.len);
    buf_free(&conv);
    if (comment.len > 0) {
        buf_puts(out, "  ");
        buf_append(out, comment.ptr, comment.len);
    }
}

/* -------------------------------------------------------------------------
 * LED / Marlin / Klipper / Retraction / Purge helpers
 * ------------------------------------------------------------------------- */

static int encode_led_color(double r, double g, double b, double w) {
    int rb = (int)llround((r + w) * 255.0);
    int gb = (int)llround((g + w) * 255.0);
    int bb = (int)llround((b + w) * 255.0);
    if (rb < 0) rb = 0; else if (rb > 255) rb = 255;
    if (gb < 0) gb = 0; else if (gb > 255) gb = 255;
    if (bb < 0) bb = 0; else if (bb > 255) bb = 255;
    return (rb << 16) | (gb << 8) | bb;
}

static void buf_led_call(Buf *out, int color, int chain, int index, Str comment) {
    char tmp[64];
    snprintf(tmp, sizeof(tmp), "M183 P%d Q%d", color, chain * 100 + index);
    buf_puts(out, tmp);
    if (comment.len > 0) {
        buf_puts(out, "  ");
        buf_append(out, comment.ptr, comment.len);
    }
}

static void handle_set_led(Str stripped, const ConvertOpts *opts, Str comment, Buf *out, Buf *note) {
    if (stripped.len > 7 && !is_space((unsigned char)stripped.ptr[7])) {
        buf_commented(out, stripped, "not a command", comment);
        return;
    }
    /* Parse KEY=VAL pairs from stripped[7:] */
    Str rest = {stripped.ptr + 7, stripped.len > 7 ? stripped.len - 7 : 0};
    Str led = {NULL, 0};
    double red = 0.0, green = 0.0, blue = 0.0, white = 0.0;
    bool has_index = false;
    int index = 0;
    size_t i = 0;
    while (i < rest.len) {
        while (i < rest.len && !(isalpha((unsigned char)rest.ptr[i]) || rest.ptr[i] == '_')) i++;
        size_t ks = i;
        while (i < rest.len && (isalpha((unsigned char)rest.ptr[i]) || rest.ptr[i] == '_')) i++;
        size_t ke = i;
        size_t j = i;
        while (j < rest.len && is_space((unsigned char)rest.ptr[j])) j++;
        if (ke > ks && j < rest.len && rest.ptr[j] == '=') {
            j++;
            while (j < rest.len && is_space((unsigned char)rest.ptr[j])) j++;
            size_t vs = j;
            while (j < rest.len && !is_space((unsigned char)rest.ptr[j])) j++;
            size_t ve = j;
            i = j;
            if (ve > vs) {
                Str key = {rest.ptr + ks, ke - ks};
                Str val = {rest.ptr + vs, ve - vs};
                char vbuf[64];
                size_t vlen = val.len < sizeof(vbuf) - 1 ? val.len : sizeof(vbuf) - 1;
                memcpy(vbuf, val.ptr, vlen);
                vbuf[vlen] = '\0';
                char *ep = NULL;
                if (str_ieq(key, "LED")) {
                    led = val;
                } else if (str_ieq(key, "RED") || str_ieq(key, "GREEN") ||
                           str_ieq(key, "BLUE") || str_ieq(key, "WHITE")) {
                    double dv = strtod(vbuf, &ep);
                    if (!ep || *ep != '\0') {
                        char err[128];
                        snprintf(err, sizeof(err), "SET_LED: could not convert string to float: '%s'", vbuf);
                        buf_commented(out, stripped, err, comment);
                        buf_py_repr(note, stripped);
                        buf_puts(note, ": ");
                        buf_puts(note, err);
                        return;
                    }
                    if (dv < 0.0 || dv > 1.0) {
                        char upk[16];
                        for (size_t k = 0; k < key.len && k < 15; k++) upk[k] = (char)toupper((unsigned char)key.ptr[k]);
                        upk[key.len < 15 ? key.len : 15] = '\0';
                        char err[128];
                        snprintf(err, sizeof(err), "SET_LED: %s %g is outside 0.0 ... 1.0", upk, dv);
                        buf_commented(out, stripped, err, comment);
                        buf_py_repr(note, stripped);
                        buf_puts(note, ": ");
                        buf_puts(note, err);
                        return;
                    }
                    if (str_ieq(key, "RED")) red = dv;
                    else if (str_ieq(key, "GREEN")) green = dv;
                    else if (str_ieq(key, "BLUE")) blue = dv;
                    else white = dv;
                } else if (str_ieq(key, "INDEX")) {
                    long iv = strtol(vbuf, &ep, 10);
                    if (!ep || *ep != '\0') {
                        char err[128];
                        snprintf(err, sizeof(err), "SET_LED: invalid literal for int() with base 10: '%s'", vbuf);
                        buf_commented(out, stripped, err, comment);
                        buf_py_repr(note, stripped);
                        buf_puts(note, ": ");
                        buf_puts(note, err);
                        return;
                    }
                    has_index = true;
                    index = (int)iv;
                }
            }
        }
    }
    if (led.len == 0) {
        buf_commented(out, stripped, "SET_LED needs LED=<name>", comment);
        buf_py_repr(note, stripped);
        buf_puts(note, ": SET_LED needs LED=<name>");
        return;
    }
    if (has_index && index < 1) {
        buf_commented(out, stripped, "SET_LED: INDEX counts from 1", comment);
        buf_py_repr(note, stripped);
        buf_puts(note, ": SET_LED: INDEX counts from 1");
        return;
    }
    int chain = find_led(opts, led);
    if (chain < 0) {
        char low[128];
        size_t ln = led.len < sizeof(low) - 1 ? led.len : sizeof(low) - 1;
        for (size_t k = 0; k < ln; k++) low[k] = (char)tolower((unsigned char)led.ptr[k]);
        low[ln] = '\0';
        char rsn[160];
        snprintf(rsn, sizeof(rsn), "no LED '%s'", low);
        buf_commented(out, stripped, rsn, comment);
        buf_py_repr(note, stripped);
        snprintf(rsn, sizeof(rsn), ": no [neopixel %s]", low);
        buf_puts(note, rsn);
        return;
    }
    int color = encode_led_color(red, green, blue, white);
    buf_led_call(out, color, chain, has_index ? index : 0, comment);
}

static void handle_tool_change(Str stripped, const char *tool_raw, size_t tool_len,
                               const ConvertOpts *opts, ConvState *st, Str comment,
                               Buf *out, Buf *note) {
    if (opts->tool_slots <= 0) {
        buf_commented(out, stripped, "extruder select: one extruder", comment);
        return;
    }
    if (!tool_raw || tool_len == 0) {
        buf_commented(out, stripped, "tool change without a number", comment);
        return;
    }
    char tmp[64];
    size_t tl = tool_len < sizeof(tmp) - 1 ? tool_len : sizeof(tmp) - 1;
    memcpy(tmp, tool_raw, tl);
    tmp[tl] = '\0';
    char *ep = NULL;
    double dv = strtod(tmp, &ep);
    if (!ep || *ep != '\0') {
        buf_commented(out, stripped, "tool change without a number", comment);
        return;
    }
    int slot = (int)dv;
    if (slot < 0 || slot >= opts->tool_slots) {
        char rsn[128];
        snprintf(rsn, sizeof(rsn), "no slot %d: the filament unit has %d", slot, opts->tool_slots);
        buf_commented(out, stripped, rsn, comment);
        snprintf(rsn, sizeof(rsn), "T%d commented out (no such slot)", slot);
        buf_puts(note, rsn);
        return;
    }
    st->uses_m600 = true;
    buf_ve_zero(out, st);
    char mcmd[32];
    snprintf(mcmd, sizeof(mcmd), "M640 P%d", slot);
    buf_puts(out, mcmd);
    if (comment.len > 0) {
        buf_puts(out, "  ");
        buf_append(out, comment.ptr, comment.len);
    }
}

static bool is_timelapse_cmd(Str s) {
    if (str_istarts_with(s, "TIMELAPSE_TAKE_FRAME") &&
        (s.len == 20 || !(isalnum((unsigned char)s.ptr[20]) || s.ptr[20] == '_'))) return true;
    if (s.len >= 4 && (s.ptr[0] == 'M' || s.ptr[0] == 'm')) {
        size_t j = 1;
        while (j < s.len && s.ptr[j] == '0') j++;
        if (j + 3 <= s.len && memcmp(s.ptr + j, "240", 3) == 0 &&
            (j + 3 == s.len || (!isdigit((unsigned char)s.ptr[j + 3]) && s.ptr[j + 3] != '.'))) {
            return true;
        }
        if (j + 3 <= s.len && memcmp(s.ptr + j, "971", 3) == 0) {
            size_t k = j + 3;
            if (k < s.len && is_space((unsigned char)s.ptr[k])) {
                while (k < s.len && is_space((unsigned char)s.ptr[k])) k++;
                if (k + 3 <= s.len && (s.ptr[k] == 'S' || s.ptr[k] == 's') &&
                    s.ptr[k + 1] == '1' && s.ptr[k + 2] == '1' &&
                    (k + 3 == s.len || !(isalnum((unsigned char)s.ptr[k + 3]) || s.ptr[k + 3] == '_'))) {
                    return true;
                }
            }
        }
    }
    return false;
}

static bool is_purge_cmd(Str s) {
    if (str_istarts_with(s, "LINE_PURGE") &&
        (s.len == 10 || !(isalnum((unsigned char)s.ptr[10]) || s.ptr[10] == '_'))) return true;
    if (str_istarts_with(s, "ADAPTIVE_PURGE") &&
        (s.len == 14 || !(isalnum((unsigned char)s.ptr[14]) || s.ptr[14] == '_'))) return true;
    return false;
}

static bool handle_special_line(Str stripped, const ConvertOpts *opts, ConvState *st,
                                Str comment, Buf *out, Buf *note) {
    if (is_timelapse_cmd(stripped) && !is_macro(opts, (Str){"timelapse_take_frame", 20})) {
        buf_ve_zero(out, st);
        buf_puts(out, "G4 P");
        buf_fmt_num(out, TIMELAPSE_DWELL_S);
        buf_puts(out, "  ; [timelapse frame] ");
        buf_append(out, stripped.ptr, stripped.len);
        if (comment.len > 0) {
            buf_puts(out, "  ");
            buf_append(out, comment.ptr, comment.len);
        }
        return true;
    }

    /* First whitespace-delimited token */
    size_t kw_len = 0;
    while (kw_len < stripped.len && !is_space((unsigned char)stripped.ptr[kw_len])) kw_len++;
    Str kw = {stripped.ptr, kw_len};

    if (is_purge_cmd(stripped) && !is_macro(opts, kw)) {
        if (st->n_purges == st->cap_purges) {
            st->cap_purges = st->cap_purges ? st->cap_purges * 2 : 4;
            st->purges = (PurgePoint *)realloc(st->purges, (size_t)st->cap_purges * sizeof(PurgePoint));
        }
        PurgePoint *pp = &st->purges[st->n_purges];
        pp->source = (char *)malloc(stripped.len + 1);
        memcpy(pp->source, stripped.ptr, stripped.len);
        pp->source[stripped.len] = '\0';
        pp->a_total = st->a_total;
        pp->xyz_relative = st->xyz_relative;
        pp->ve = st->ve;
        pp->ve_q = st->ve_q;
        pp->has_feed = st->has_feed;
        pp->feed = st->feed;
        pp->motion = st->motion;
        char ph[32];
        snprintf(ph, sizeof(ph), "%s%d", PURGE_PLACEHOLDER, st->n_purges);
        st->n_purges++;
        buf_puts(out, ph);
        return true;
    }

    if ((str_ieq(kw, "Z_TILT_ADJUST") || str_ieq(kw, "BED_MESH_CALIBRATE")) && !is_macro(opts, kw)) {
        if (st->printing) {
            buf_commented(out, stripped, "probing mid-program: not possible", comment);
            buf_py_repr(note, stripped);
            buf_puts(note, " commented out");
            return true;
        }
        int step_idx;
        const char *what;
        if (str_ieq(kw, "Z_TILT_ADJUST")) {
            step_idx = 1;
            what = "Z_TILT_ADJUST";
        } else {
            bool adaptive = false;
            for (size_t i = 0; i + 8 < stripped.len; i++) {
                bool wb = (i == 0) || !(isalnum((unsigned char)stripped.ptr[i - 1]) || stripped.ptr[i - 1] == '_');
                if (wb && str_istarts_with((Str){stripped.ptr + i, stripped.len - i}, "ADAPTIVE")) {
                    size_t j = i + 8;
                    while (j < stripped.len && is_space((unsigned char)stripped.ptr[j])) j++;
                    if (j < stripped.len && stripped.ptr[j] == '=') {
                        j++;
                        while (j < stripped.len && is_space((unsigned char)stripped.ptr[j])) j++;
                        size_t vs = j;
                        while (j < stripped.len && !is_space((unsigned char)stripped.ptr[j])) j++;
                        Str val = {stripped.ptr + vs, j - vs};
                        if (val.len > 0 && !str_ieq(val, "0") && !str_ieq(val, "false")) adaptive = true;
                        break;
                    }
                }
            }
            if (adaptive) {
                step_idx = 4;
                what = "the bed mesh over the print's area";
            } else {
                step_idx = 3;
                what = "the bed mesh";
            }
        }
        st->prestart[step_idx] = true;
        st->has_prestart = true;
        char rsn[96];
        snprintf(rsn, sizeof(rsn), "runs before the program: %s", what);
        buf_commented(out, stripped, rsn, comment);
        return true;
    }

    if (str_istarts_with(stripped, "ACE_CHANGE_TOOL")) {
        const char *tool_raw = NULL;
        size_t tool_len = 0;
        for (size_t i = 0; i + 4 < stripped.len; i++) {
            if (str_istarts_with((Str){stripped.ptr + i, stripped.len - i}, "TOOL")) {
                size_t j = i + 4;
                while (j < stripped.len && is_space((unsigned char)stripped.ptr[j])) j++;
                if (j < stripped.len && stripped.ptr[j] == '=') {
                    j++;
                    while (j < stripped.len && is_space((unsigned char)stripped.ptr[j])) j++;
                    size_t vs = j;
                    if (j < stripped.len && stripped.ptr[j] == '-') j++;
                    size_t dstart = j;
                    while (j < stripped.len && isdigit((unsigned char)stripped.ptr[j])) j++;
                    if (j > dstart) {
                        tool_raw = stripped.ptr + vs;
                        tool_len = j - vs;
                        break;
                    }
                }
            }
        }
        handle_tool_change(stripped, tool_raw, tool_len, opts, st, comment, out, note);
        return true;
    }

    if (str_istarts_with(stripped, "SET_LED")) {
        handle_set_led(stripped, opts, comment, out, note);
        return true;
    }

    if (str_istarts_with(stripped, "SET_GCODE_OFFSET")) {
        bool has_z = false, has_za = false;
        double zval = 0.0, zaval = 0.0;
        size_t i = 0;
        while (i < stripped.len) {
            while (i < stripped.len && !(isalpha((unsigned char)stripped.ptr[i]) || stripped.ptr[i] == '_')) i++;
            size_t ks = i;
            while (i < stripped.len && (isalpha((unsigned char)stripped.ptr[i]) || stripped.ptr[i] == '_')) i++;
            size_t ke = i;
            size_t j = i;
            while (j < stripped.len && is_space((unsigned char)stripped.ptr[j])) j++;
            if (ke > ks && j < stripped.len && stripped.ptr[j] == '=') {
                j++;
                while (j < stripped.len && is_space((unsigned char)stripped.ptr[j])) j++;
                size_t end = scan_number(stripped.ptr, stripped.len, j);
                if (end > j) {
                    Str key = {stripped.ptr + ks, ke - ks};
                    double v = parse_double_slice(stripped.ptr + j, end - j);
                    if (str_ieq(key, "Z_ADJUST")) { has_za = true; zaval = v; }
                    else if (str_ieq(key, "Z")) { has_z = true; zval = v; }
                    i = end;
                }
            }
        }
        if (has_za) {
            buf_puts(out, "M185 P");
            buf_fmt_num(out, zaval);
            buf_puts(out, " Q1");
            if (comment.len > 0) { buf_puts(out, "  "); buf_append(out, comment.ptr, comment.len); }
            return true;
        }
        if (has_z) {
            buf_puts(out, "M185 P");
            buf_fmt_num(out, zval);
            buf_puts(out, " Q0");
            if (comment.len > 0) { buf_puts(out, "  "); buf_append(out, comment.ptr, comment.len); }
            return true;
        }
        buf_commented(out, stripped, "only Z / Z_ADJUST", comment);
        buf_py_repr(note, stripped);
        buf_puts(note, ": only Z / Z_ADJUST");
        return true;
    }

    if (str_istarts_with(stripped, "SET_PRESSURE_ADVANCE")) {
        for (size_t i = 0; i + 7 < stripped.len; i++) {
            if (str_istarts_with((Str){stripped.ptr + i, stripped.len - i}, "ADVANCE")) {
                size_t j = i + 7;
                while (j < stripped.len && is_space((unsigned char)stripped.ptr[j])) j++;
                if (j < stripped.len && stripped.ptr[j] == '=') {
                    j++;
                    while (j < stripped.len && is_space((unsigned char)stripped.ptr[j])) j++;
                    size_t end = scan_number(stripped.ptr, stripped.len, j);
                    if (end > j) {
                        double v = parse_double_slice(stripped.ptr + j, end - j);
                        buf_puts(out, "M186 P");
                        buf_fmt_num(out, v);
                        if (comment.len > 0) { buf_puts(out, "  "); buf_append(out, comment.ptr, comment.len); }
                        return true;
                    }
                }
            }
        }
        buf_commented(out, stripped, "only ADVANCE=", comment);
        return true;
    }

    /* Macro call: ^([A-Za-z_][A-Za-z0-9_]*)(?:\s+(.*))?$ and NOT _WORD.match(stripped) */
    if ((isalpha((unsigned char)stripped.ptr[0]) || stripped.ptr[0] == '_') && !starts_with_word(stripped)) {
        size_t mlen = 1;
        while (mlen < stripped.len && (isalnum((unsigned char)stripped.ptr[mlen]) || stripped.ptr[mlen] == '_')) mlen++;
        if (mlen == stripped.len || is_space((unsigned char)stripped.ptr[mlen])) {
            Str mname = {stripped.ptr, mlen};
            char low[128];
            size_t ln = mlen < sizeof(low) - 1 ? mlen : sizeof(low) - 1;
            for (size_t k = 0; k < ln; k++) low[k] = (char)tolower((unsigned char)mname.ptr[k]);
            low[ln] = '\0';

            if (is_macro(opts, mname)) {
                buf_puts(out, "o<");
                buf_puts(out, low);
                buf_puts(out, "> call");
                size_t j = mlen;
                while (j < stripped.len && is_space((unsigned char)stripped.ptr[j])) j++;
                while (j < stripped.len) {
                    size_t end = scan_number(stripped.ptr, stripped.len, j);
                    if (end > j) {
                        buf_puts(out, " [");
                        buf_append(out, stripped.ptr + j, end - j);
                        buf_putc(out, ']');
                        j = end;
                    } else {
                        j++;
                    }
                }
                if (comment.len > 0) { buf_puts(out, "  "); buf_append(out, comment.ptr, comment.len); }
                return true;
            }
            char rsn[160];
            snprintf(rsn, sizeof(rsn), "no macro '%s'", low);
            buf_commented(out, stripped, rsn, comment);
            buf_py_repr(note, stripped);
            snprintf(rsn, sizeof(rsn), ": no macro %s.ngc", low);
            buf_puts(note, rsn);
            return true;
        }
    }

    if (str_istarts_with(stripped, "M117")) {
        Str msg = str_trim((Str){stripped.ptr + 4, stripped.len > 4 ? stripped.len - 4 : 0});
        buf_puts(out, "(MSG, ");
        for (size_t i = 0; i < msg.len; i++) {
            char c = msg.ptr[i];
            if (c == '(') c = '[';
            else if (c == ')') c = ']';
            buf_putc(out, c);
        }
        buf_putc(out, ')');
        if (comment.len > 0) { buf_puts(out, "  "); buf_append(out, comment.ptr, comment.len); }
        return true;
    }

    return false;
}

static void handle_remapped_mcode(int m, const Word *words, int nwords, Str comment, Buf *out) {
    const Word *ws = last_word(words, nwords, 'S');
    const Word *wr = last_word(words, nwords, 'R');
    const Word *wp = last_word(words, nwords, 'P');
    const Word *wt = last_word(words, nwords, 'T');

    const Word *val = (ws && ws->raw_len > 0) ? ws : wr;
    const Word *idx = NULL;
    if (m == 106 || m == 107) {
        idx = wp;
    } else {
        idx = wt;
        if (!val) val = wp;
    }
    char mstr[16];
    snprintf(mstr, sizeof(mstr), "M%d", m);
    buf_puts(out, mstr);
    if (m == 106 && !val) {
        buf_puts(out, " P255");
    } else if (val && m != 107) {
        buf_puts(out, " P");
        buf_append(out, val->raw, val->raw_len);
    }
    if (idx) {
        buf_puts(out, " Q");
        buf_append(out, idx->raw, idx->raw_len);
    }
    if (comment.len > 0) {
        buf_puts(out, "  ");
        buf_append(out, comment.ptr, comment.len);
    }
}

static void convert_words_line(Str raw, Str code, Str stripped, Str comment,
                               const ConvertOpts *opts, ConvState *st,
                               const Word *words, int nwords, uint32_t mask,
                               Buf *out, Buf *note) {
    if (nwords == 0) {
        buf_append(out, raw.ptr, raw.len);
        return;
    }

    bool has_g = (mask & lbit('G')) != 0;
    bool has_m = (mask & lbit('M')) != 0;
    bool has_g28_29 = false, has_g92 = false, has_g4 = false;
    double first_g = -1.0;
    int gcount = 0;
    int first_m = -1;
    int mcount = 0;

    if (has_g) {
        for (int i = 0; i < nwords; i++) {
            if (words[i].letter == 'G') {
                double g = words[i].val;
                if (gcount == 0) first_g = g;
                gcount++;
                if (g == 90.0) { st->xyz_relative = false; st->e_relative = false; }
                else if (g == 91.0) { st->xyz_relative = true; st->e_relative = true; }
                else if (g == 28.0 || g == 29.0) has_g28_29 = true;
                else if (g == 92.0) has_g92 = true;
                else if (g == 4.0) has_g4 = true;
            }
        }
    }
    if (has_m) {
        for (int i = 0; i < nwords; i++) {
            if (words[i].letter == 'M') {
                int m = (int)words[i].val;
                if (mcount == 0) first_m = m;
                mcount++;
                if (m == 2 || m == 30) st->has_end = true;
            }
        }
    }

    if (has_g28_29) {
        bool leveling = false;
        for (int i = 0; i < nwords; i++) {
            if (words[i].letter == 'G' && words[i].val == 29.0) { leveling = true; break; }
        }
        if (!st->printing) {
            int step = leveling ? 2 : 0;
            st->prestart[step] = true;
            st->has_prestart = true;
            buf_commented(out, stripped,
                          leveling ? "runs before the program: Z_TILT_ADJUST"
                                   : "runs before the program: the homing routine",
                          comment);
            return;
        }
        if (leveling) {
            buf_commented(out, stripped, "leveling mid-program: not possible", comment);
            buf_py_repr(note, stripped);
            buf_puts(note, " commented out");
            return;
        }
        bool ax = false, ay = false, az = false;
        for (size_t i = 0; i < stripped.len; i++) {
            char up = (char)toupper((unsigned char)stripped.ptr[i]);
            if (up == 'X') ax = true;
            else if (up == 'Y') ay = true;
            else if (up == 'Z') az = true;
        }
        if (!ax && !ay && !az) ax = ay = az = true;
        char cmd[64];
        snprintf(cmd, sizeof(cmd), "o<g28> call [%d] [%d] [%d]  ; ", ax ? 1 : 0, ay ? 1 : 0, az ? 1 : 0);
        buf_puts(out, cmd);
        buf_append(out, stripped.ptr, stripped.len);
        buf_puts(out, " -> to the home position");
        if (comment.len > 0) { buf_putc(out, ' '); buf_append(out, comment.ptr, comment.len); }
        return;
    }

    if (has_g92) {
        const Word *ew = last_word(words, nwords, 'E');
        if (ew) st->e_position = ew->val;
        bool any_xyz = false;
        for (int i = 0; i < nwords; i++) {
            if (words[i].letter == 'X' || words[i].letter == 'Y' || words[i].letter == 'Z') {
                any_xyz = true;
                break;
            }
        }
        if (any_xyz) {
            buf_puts(out, "G92");
            for (int i = 0; i < nwords; i++) {
                if (words[i].letter == 'X' || words[i].letter == 'Y' || words[i].letter == 'Z') {
                    buf_putc(out, ' ');
                    buf_putc(out, words[i].letter);
                    buf_append(out, words[i].raw, words[i].raw_len);
                }
            }
            if (comment.len > 0) { buf_puts(out, "  "); buf_append(out, comment.ptr, comment.len); }
            return;
        }
        buf_commented(out, stripped, "E reset: handled by the converter", comment);
        return;
    }

    if (gcount > 0 && (first_g == 10.0 || first_g == 11.0) && !(mask & lbit('L'))) {
        bool unretract = (first_g == 11.0);
        if (!opts->has_retraction || opts->retract_length <= 0.0) {
            buf_commented(out, stripped, "firmware retraction: no [firmware_retraction]", comment);
            buf_py_repr(note, stripped);
            buf_puts(note, ": no [firmware_retraction] retract_length");
            return;
        }
        if (unretract != st->retracted) {
            buf_commented(out, stripped,
                          unretract ? "already unretracted" : "already retracted", comment);
            return;
        }
        double delta = unretract ? (opts->retract_length + opts->unretract_extra_length) : -opts->retract_length;
        double speed = unretract ? opts->unretract_speed : opts->retract_speed;
        st->retracted = !unretract;
        st->a_total += delta;
        st->a_used = true;
        double a = st->xyz_relative ? delta : st->a_total;
        buf_ve_zero(out, st);
        buf_puts(out, "G1 A");
        buf_fmt_num(out, a);
        buf_puts(out, " F");
        buf_fmt_num(out, speed * 60.0);
        buf_puts(out, "  ; [");
        buf_append(out, stripped.ptr, stripped.len);
        buf_puts(out, ": firmware retraction]");
        if (comment.len > 0) { buf_putc(out, ' '); buf_append(out, comment.ptr, comment.len); }
        if (st->has_feed) {
            buf_puts(out, "\nF");
            buf_fmt_num(out, st->feed);
            buf_puts(out, "  ; [the file's feed rate again]");
        }
        return;
    }

    if (has_g4) {
        const Word *ws = last_word(words, nwords, 'S');
        const Word *wp = last_word(words, nwords, 'P');
        double secs = ws ? ws->val : (wp ? wp->val / 1000.0 : 0.0);
        buf_puts(out, "G4 P");
        buf_fmt_num(out, secs);
        if (comment.len > 0) { buf_puts(out, "  "); buf_append(out, comment.ptr, comment.len); }
        return;
    }

    if ((mask & lbit('T')) && !has_m && !has_g) {
        const Word *wt = last_word(words, nwords, 'T');
        handle_tool_change(stripped, wt ? wt->raw : NULL, wt ? wt->raw_len : 0,
                           opts, st, comment, out, note);
        return;
    }

    if (mcount > 0) {
        int m = first_m;
        if ((m == 140 || m == 190) && !st->printing && (mask & lbit('S'))) {
            double sv = last_word(words, nwords, 'S')->val;
            st->bed = sv > 0.0 ? sv : 0.0;
        }
        if (m == 82) {
            st->e_relative = false;
            buf_commented(out, stripped, "absolute E: handled by the converter", comment);
            return;
        }
        if (m == 83) {
            st->e_relative = true;
            buf_commented(out, stripped, "relative E: handled by the converter", comment);
            return;
        }
        if ((m == 106 || m == 107) && opts->part_fans >= 0) {
            const Word *wp = last_word(words, nwords, 'P');
            double fv = wp ? wp->val : 0.0;
            bool valid_fan = (fv >= 0.0 && fv == (double)(int)fv);
            int fan = valid_fan ? (int)fv : -1;
            if (!valid_fan || fan >= opts->part_fans) {
                char rsn[96];
                if (opts->part_fans == 0 || !valid_fan) {
                    snprintf(rsn, sizeof(rsn), "this machine has no part fan");
                } else {
                    snprintf(rsn, sizeof(rsn), "no part fan %d on this machine", fan);
                }
                buf_commented(out, stripped, rsn, comment);
                char nbuf[128];
                snprintf(nbuf, sizeof(nbuf), "M%d commented out: %s", m, rsn);
                buf_puts(note, nbuf);
                return;
            }
        }
        if (is_remapped_mcode(m)) {
            handle_remapped_mcode(m, words, nwords, comment, out);
            return;
        }
        if (m == 150 && opts->n_leds > 0) {
            double r = 0, u = 0, b = 0, w = 0, p = 255.0, s_strip = 0.0;
            int idx = 0;
            for (int i = 0; i < nwords; i++) {
                switch (words[i].letter) {
                    case 'R': r = words[i].val; break;
                    case 'U': u = words[i].val; break;
                    case 'B': b = words[i].val; break;
                    case 'W': w = words[i].val; break;
                    case 'P': p = words[i].val; break;
                    case 'S': s_strip = words[i].val; break;
                    case 'I': idx = (words[i].val >= 0.0) ? ((int)words[i].val + 1) : 0; break;
                }
            }
            double scale = p / 255.0 / 255.0;
            int color = encode_led_color(r * scale, u * scale, b * scale, w * scale);
            buf_led_call(out, color, (int)s_strip, idx, comment);
            return;
        }
        if (m == 221) {
            const Word *ws = last_word(words, nwords, 'S');
            if (!ws) {
                buf_commented(out, stripped, "M221 without S", comment);
                return;
            }
            buf_puts(out, "M184 P");
            buf_append(out, ws->raw, ws->raw_len);
            if (comment.len > 0) { buf_puts(out, "  "); buf_append(out, comment.ptr, comment.len); }
            return;
        }
        if (m == 900) {
            const Word *wk = last_word(words, nwords, 'K');
            if (!wk) {
                buf_commented(out, stripped, "M900 without K", comment);
                return;
            }
            buf_puts(out, "M186 P");
            buf_append(out, wk->raw, wk->raw_len);
            if (comment.len > 0) { buf_puts(out, "  "); buf_append(out, comment.ptr, comment.len); }
            return;
        }
        if (m == 600) {
            st->uses_m600 = true;
            buf_ve_zero(out, st);
            buf_puts(out, "M600");
            if (comment.len > 0) { buf_puts(out, "  "); buf_append(out, comment.ptr, comment.len); }
            return;
        }
        if ((m == 2 || m == 30) && st->ve) {
            buf_ve_zero(out, st);
            buf_append(out, raw.ptr, raw.len);
            return;
        }
        if (!is_linuxcnc_mcode(m) && !(m >= 100 && m <= 199)) {
            buf_commented(out, stripped, "not a LinuxCNC M-code", comment);
            char nbuf[48];
            snprintf(nbuf, sizeof(nbuf), "M%d commented out", m);
            buf_puts(note, nbuf);
            return;
        }
        buf_append(out, raw.ptr, raw.len);
        return;
    }

    if (mask & lbit('E')) {
        do_extrude(code, words, nwords, mask, st, comment, out);
        return;
    }
    if (st->ve && (mask & (lbit('X') | lbit('Y') | lbit('Z')))) {
        buf_ve_zero(out, st);
        buf_append(out, raw.ptr, raw.len);
        return;
    }
    buf_append(out, raw.ptr, raw.len);
}

static void limit_line_length(Buf *line, Buf *cut_note) {
    if (line->len <= MAX_LINE) return; /* fast path: bytes <= 252 => chars <= 252 */
    if (utf8_char_len(line->data, line->len) <= MAX_LINE) return;

    Str s = {line->data, line->len};
    Str code, comment;
    split_comment(s, &code, &comment);
    Str cr = str_rtrim(code);
    if (utf8_char_len(cr.ptr, cr.len) <= CUT_AT) {
        size_t boff = utf8_byte_offset(line->data, line->len, CUT_AT);
        line->len = boff;
        line->data[boff] = '\0';
        buf_puts(line, "...");
    } else {
        size_t boff = utf8_byte_offset(line->data, line->len, CUT_AT - 2);
        Buf nb;
        buf_init(&nb, boff + 8);
        buf_puts(&nb, "; ");
        buf_append(&nb, line->data, boff);
        buf_puts(&nb, "...");
        buf_free(line);
        *line = nb;
        char msg[64];
        snprintf(msg, sizeof(msg), "longer than %d characters: commented out", MAX_LINE);
        buf_puts(cut_note, msg);
    }
}

/* Close an open object exclusion block */
static void close_object_block(OutLines *out, bool *has_block, size_t block_start,
                               int block_obj_idx, int *label, const ConvState *st) {
    if (!*has_block) return;
    *has_block = false;

    bool any_move = false;
    for (size_t i = block_start; i < out->count && !any_move; i++) {
        const char *p = out->items[i];
        while (*p) {
            const char *nl = strchr(p, '\n');
            size_t len = nl ? (size_t)(nl - p) : strlen(p);
            if (is_move_line((Str){p, len})) {
                any_move = true;
                break;
            }
            if (!nl) break;
            p = nl + 1;
        }
    }
    if (!any_move) return;

    (*label)++;
    char name[32];
    snprintf(name, sizeof(name), "o<exclude_%d>", *label);

    size_t body_count = out->count - block_start;
    char **body = (char **)malloc(body_count * sizeof(char *));
    memcpy(body, out->items + block_start, body_count * sizeof(char *));
    out->count = block_start;

    /* Opening if line */
    Buf hdr;
    buf_init(&hdr, 128);
    buf_puts(&hdr, name);
    char mid[96];
    snprintf(mid, sizeof(mid), " if [#<_hal[webgui.exclude-object-%d]> GT 0]  ; [object ", block_obj_idx);
    buf_puts(&hdr, mid);
    const char *oname = st->objects[block_obj_idx];
    buf_py_repr(&hdr, (Str){oname, strlen(oname)});
    buf_puts(&hdr, " excluded]");
    out_lines_push_owned(out, hdr.data);

    /* Skip branch: non-move non-empty code sublines */
    for (size_t i = 0; i < body_count; i++) {
        const char *p = body[i];
        while (*p) {
            const char *nl = strchr(p, '\n');
            size_t len = nl ? (size_t)(nl - p) : strlen(p);
            Str part = {p, len};
            Str code, comment;
            split_comment(part, &code, &comment);
            if (!is_move_line(part) && str_trim(code).len > 0) {
                out_lines_push_copy(out, part.ptr, part.len);
            }
            if (!nl) break;
            p = nl + 1;
        }
    }
    if (!st->xyz_relative) {
        Buf ga;
        buf_init(&ga, 80);
        buf_puts(&ga, "G92 A");
        buf_fmt_num(&ga, st->a_total);
        buf_puts(&ga, "  ; [excluded object: A as if it had been printed]");
        out_lines_push_owned(out, ga.data);
    }
    if (st->has_feed) {
        Buf fd;
        buf_init(&fd, 64);
        buf_puts(&fd, "F");
        buf_fmt_num(&fd, st->feed);
        buf_puts(&fd, "  ; [excluded object: its last feed rate]");
        out_lines_push_owned(out, fd.data);
    }

    Buf els;
    buf_init(&els, 40);
    buf_puts(&els, name);
    buf_puts(&els, " else");
    out_lines_push_owned(out, els.data);

    for (size_t i = 0; i < body_count; i++) {
        out_lines_push_owned(out, body[i]);
    }
    free(body);

    Buf end;
    buf_init(&end, 40);
    buf_puts(&end, name);
    buf_puts(&end, " endif");
    out_lines_push_owned(out, end.data);
}

static char *expand_purge_line(const PurgePoint *pt, const ConvertOpts *opts,
                               const ConvState *st, Buf *note, bool *a_used_out) {
    Buf out;
    buf_init(&out, 256);
    if (!st->has_bounds) {
        buf_puts(&out, "; ");
        buf_puts(&out, pt->source);
        buf_puts(&out, "  ; [no purge line: the file extrudes nowhere]");
        buf_py_repr(note, (Str){pt->source, strlen(pt->source)});
        buf_puts(note, ": no print area, no purge line");
        return out.data;
    }
    double x0 = st->bounds[0], y0 = st->bounds[1], x1 = st->bounds[2];
    double lo_x = opts->has_bed ? opts->bed_x0 : -INFINITY;
    double lo_y = opts->has_bed ? opts->bed_y0 : -INFINITY;
    double hi_x = opts->has_bed ? opts->bed_x1 : INFINITY;

    double p_height = opts->has_purge ? opts->purge_height : 0.8;
    double p_margin = opts->has_purge ? opts->purge_margin : 10.0;
    double p_amount = opts->has_purge ? opts->purge_amount : 30.0;
    double p_flow = opts->has_purge ? opts->flow_rate : 12.0;
    double p_tip = opts->has_purge ? opts->tip_distance : 0.0;

    double start = (x0 + x1) / 2.0 - p_amount / 2.0;
    if (start < lo_x) start = lo_x;
    double end = start + p_amount;
    if (end > hi_x) end = hi_x;
    double y = y0 - p_margin;
    if (y < lo_y) y = lo_y;

    if (end - start < PURGE_MIN_LENGTH) {
        buf_puts(&out, "; ");
        buf_puts(&out, pt->source);
        buf_puts(&out, "  ; [no purge line: no room on the bed]");
        buf_py_repr(note, (Str){pt->source, strlen(pt->source)});
        buf_puts(note, ": no room for the purge line on the bed");
        return out.data;
    }

    double amount = p_amount * (end - start) / p_amount;
    double feed = rint((p_flow / FILAMENT_AREA * (end - start) / amount * 60.0) * 10.0) / 10.0;

    buf_puts(&out, "; ");
    buf_puts(&out, pt->source);
    buf_puts(&out, "  ; [adaptive purge line: X");
    buf_fmt_num(&out, start);
    buf_puts(&out, "..");
    buf_fmt_num(&out, end);
    buf_puts(&out, " Y");
    buf_fmt_num(&out, y);
    buf_puts(&out, ", ");
    buf_fmt_num(&out, amount);
    buf_puts(&out, " mm filament]");

    if (pt->xyz_relative) buf_puts(&out, "\nG90  ; [purge: absolute moves]");
    if (pt->ve && pt->ve_q != 0.0) {
        buf_putc(&out, '\n');
        buf_ve_line(&out, 0.0, "purge: travel");
    }
    buf_puts(&out, "\nG0 X"); buf_fmt_num(&out, start);
    buf_puts(&out, " Y"); buf_fmt_num(&out, y);
    buf_puts(&out, "\nG0 Z"); buf_fmt_num(&out, p_height);

    double a = pt->a_total;
    if (p_tip > 0.0) {
        a += p_tip;
        buf_puts(&out, "\nG1 A"); buf_fmt_num(&out, a);
        buf_puts(&out, " F"); buf_fmt_num(&out, feed);
        buf_puts(&out, "  ; [purge: the filament tip to the nozzle]");
    }
    if (pt->ve) {
        double pr = rint((amount / (end - start)) * 1e6) / 1e6;
        buf_putc(&out, '\n');
        buf_ve_line(&out, pr, "purge line");
        buf_puts(&out, "\nG1 X"); buf_fmt_num(&out, end);
        buf_puts(&out, " F"); buf_fmt_num(&out, feed);
        buf_putc(&out, '\n');
        buf_ve_line(&out, 0.0, "purge done");
    } else {
        a += amount;
        buf_puts(&out, "\nG1 X"); buf_fmt_num(&out, end);
        buf_puts(&out, " A"); buf_fmt_num(&out, a);
        buf_puts(&out, " F"); buf_fmt_num(&out, feed);
    }
    a -= PURGE_RETRACT_MM;
    buf_puts(&out, "\nG1 A"); buf_fmt_num(&out, a);
    buf_puts(&out, " F"); buf_fmt_num(&out, PURGE_RETRACT_F);
    buf_puts(&out, "  ; [purge: retract]");

    buf_puts(&out, "\nG92 A"); buf_fmt_num(&out, pt->a_total);
    buf_puts(&out, "  ; [purge: A as the file counts it]");

    buf_puts(&out, pt->motion == 0 ? "\nG0 Z" : "\nG1 Z");
    buf_fmt_num(&out, p_height * PURGE_LIFT_FACTOR);
    buf_puts(&out, " F"); buf_fmt_num(&out, PURGE_LIFT_F);

    if (pt->ve && pt->ve_q != 0.0) {
        buf_putc(&out, '\n');
        buf_ve_line(&out, pt->ve_q, "the file's ratio again");
    }
    if (pt->xyz_relative) buf_puts(&out, "\nG91  ; [purge: the file's relative moves again]");
    if (pt->has_feed) {
        buf_puts(&out, "\nF"); buf_fmt_num(&out, pt->feed);
        buf_puts(&out, "  ; [the file's feed rate again]");
    }
    *a_used_out = true;
    return out.data;
}

/* -------------------------------------------------------------------------
 * Public C API (exported to ctypes)
 * ------------------------------------------------------------------------- */

void gcode_free(void *ptr) {
    free(ptr);
}

/*
 * Full G-code -> LinuxCNC NGC conversion.
 * Returns 0 on success, non-zero on error.
 * Caller must free *out_text and *out_notes via gcode_free().
 */
int gcode_convert(
    const char *text, size_t text_len,
    const char **macros, int n_macros,
    const char **leds, int n_leds,
    int part_fans,
    int has_retraction, double retract_length, double retract_speed,
    double unretract_extra_length, double unretract_speed,
    int tool_slots,
    int velocity_extrusion,
    int merge_moves, double merge_tolerance,
    int has_purge, double purge_height, double purge_margin,
    double purge_amount, double flow_rate, double tip_distance,
    int has_bed, double bed_x0, double bed_y0, double bed_x1, double bed_y1,
    char **out_text, size_t *out_text_len,
    char **out_notes, size_t *out_notes_len
) {
    ConvertOpts opts;
    opts.has_retraction = has_retraction != 0;
    opts.retract_length = retract_length;
    opts.retract_speed = retract_speed;
    opts.unretract_extra_length = unretract_extra_length;
    opts.unretract_speed = unretract_speed;
    opts.has_purge = has_purge != 0;
    opts.purge_height = purge_height;
    opts.purge_margin = purge_margin;
    opts.purge_amount = purge_amount;
    opts.flow_rate = flow_rate;
    opts.tip_distance = tip_distance;
    opts.has_bed = has_bed != 0;
    opts.bed_x0 = bed_x0;
    opts.bed_y0 = bed_y0;
    opts.bed_x1 = bed_x1;
    opts.bed_y1 = bed_y1;
    opts.macros = macros;
    opts.n_macros = n_macros;
    opts.leds = leds;
    opts.n_leds = n_leds;
    opts.part_fans = part_fans;
    opts.tool_slots = tool_slots;
    opts.velocity_extrusion = velocity_extrusion != 0;
    opts.merge_moves = merge_moves != 0;
    opts.merge_tolerance = merge_tolerance;

    LineList source;
    if (!split_input_lines(text, text_len, &source)) return -1;

    MergeOutput mo;
    memset(&mo, 0, sizeof(mo));
    bool did_merge = opts.merge_moves && opts.merge_tolerance > 0.0;
    if (did_merge) {
        if (!run_merge_short_moves(&source, opts.merge_tolerance, &mo)) {
            free(source.items);
            return -1;
        }
    }

    ConvState st;
    memset(&st, 0, sizeof(st));
    st.ve = opts.velocity_extrusion;
    st.motion = 1;

    OutLines out;
    out_lines_init(&out, source.count + 32);
    Buf notes;
    buf_init(&notes, 256);

    if (did_merge && mo.merged_count > 0) {
        char mbuf[128];
        snprintf(mbuf, sizeof(mbuf),
                 "%zu short printing moves merged into longer lines (within %g mm)",
                 mo.merged_count, opts.merge_tolerance);
        add_note(&notes, 0, mbuf);
    }

    bool has_block = false;
    size_t block_start = 0;
    int block_obj_idx = 0;
    int block_label = 0;
    Word words[MAX_WORDS];
    Buf note_buf, cut_note;
    buf_init(&note_buf, 128);
    buf_init(&cut_note, 64);

    for (size_t idx = 0; idx < source.count; idx++) {
        if (did_merge && mo.dropped[idx]) continue;
        Str raw = (did_merge && mo.replaced[idx])
                      ? (Str){mo.replaced[idx], strlen(mo.replaced[idx])}
                      : source.items[idx];
        size_t line_no = idx + 1;

        Str code, comment;
        split_comment(raw, &code, &comment);

        Str obj_name = {NULL, 0};
        char m486_numbuf[32];
        int marker = detect_object_marker(raw, code, &obj_name, m486_numbuf);
        if (marker == OBJ_START || marker == OBJ_END || marker == OBJ_BOUNDARY) {
            close_object_block(&out, &has_block, block_start, block_obj_idx, &block_label, &st);
        }
        if (marker == OBJ_START && obj_name.len > 0) {
            int found = -1;
            for (int k = 0; k < st.n_objects; k++) {
                if (strlen(st.objects[k]) == obj_name.len &&
                    memcmp(st.objects[k], obj_name.ptr, obj_name.len) == 0) {
                    found = k;
                    break;
                }
            }
            if (found < 0) {
                if (st.n_objects < MAX_OBJECTS) {
                    char *cp = (char *)malloc(obj_name.len + 1);
                    memcpy(cp, obj_name.ptr, obj_name.len);
                    cp[obj_name.len] = '\0';
                    found = st.n_objects;
                    st.objects[st.n_objects++] = cp;
                } else {
                    Buf nmsg;
                    buf_init(&nmsg, 96);
                    char pfx[64];
                    snprintf(pfx, sizeof(pfx), "more than %d objects: ", MAX_OBJECTS);
                    buf_puts(&nmsg, pfx);
                    buf_py_repr(&nmsg, obj_name);
                    buf_puts(&nmsg, " cannot be excluded");
                    add_note(&notes, line_no, nmsg.data);
                    buf_free(&nmsg);
                }
            }
            if (found >= 0) {
                has_block = true;
                block_start = out.count + 1;
                block_obj_idx = found;
            }
        }
        if (marker == OBJ_START || marker == OBJ_END || marker == OBJ_DEFINE) {
            if (str_trim(code).len > 0) {
                Str rt = str_trim(raw);
                Buf cl;
                buf_init(&cl, rt.len + 4);
                buf_puts(&cl, "; ");
                buf_append(&cl, rt.ptr, rt.len);
                out_lines_push_owned(&out, cl.data);
            } else {
                out_lines_push_copy(&out, raw.ptr, raw.len);
            }
            continue;
        }

        uint32_t mask = 0;
        int nwords = parse_words(code, words, MAX_WORDS, &mask);
        bool is_mv = (nwords > 0) && is_move_code(code);

        /* _track_feed */
        {
            const Word *fw = NULL;
            bool ok = true;
            for (int i = 0; i < nwords; i++) {
                if (words[i].letter == 'M' || (words[i].letter == 'G' && !is_mv)) {
                    ok = false;
                    break;
                }
                if (words[i].letter == 'F') fw = &words[i];
            }
            if (ok && fw) {
                st.has_feed = true;
                st.feed = fw->val;
            }
        }

        /* _convert_line */
        Buf line_buf;
        buf_init(&line_buf, raw.len + 64);
        note_buf.len = 0;
        if (note_buf.data) note_buf.data[0] = '\0';
        cut_note.len = 0;
        if (cut_note.data) cut_note.data[0] = '\0';

        Str stripped = str_trim(code);
        if (stripped.len == 0) {
            buf_append(&line_buf, raw.ptr, raw.len);
        } else {
            bool handled = false;
            if (!((stripped.ptr[0] == 'G' || stripped.ptr[0] == 'g') && starts_with_word(stripped))) {
                handled = handle_special_line(stripped, &opts, &st, comment, &line_buf, &note_buf);
            }
            if (!handled) {
                convert_words_line(raw, code, stripped, comment, &opts, &st,
                                   words, nwords, mask, &line_buf, &note_buf);
            }
        }

        /* _track_position */
        if (mask & lbit('G')) {
            for (int i = 0; i < nwords; i++) {
                if (words[i].letter == 'G' &&
                    (words[i].val == 0.0 || words[i].val == 1.0 || words[i].val == 2.0 || words[i].val == 3.0)) {
                    st.motion = (int)words[i].val;
                }
            }
        }
        if (is_mv) {
            if (st.xyz_relative) {
                st.has_x = st.has_y = st.has_z = false;
            } else {
                if (mask & lbit('X')) { st.has_x = true; st.x = last_word(words, nwords, 'X')->val; }
                if (mask & lbit('Y')) { st.has_y = true; st.y = last_word(words, nwords, 'Y')->val; }
                if (mask & lbit('Z')) { st.has_z = true; st.z = last_word(words, nwords, 'Z')->val; }
            }
        }

        /* _limit_length */
        limit_line_length(&line_buf, &cut_note);

        out_lines_push_owned(&out, line_buf.data);
        if (note_buf.len > 0) {
            add_note(&notes, line_no, note_buf.data);
        } else if (cut_note.len > 0) {
            add_note(&notes, line_no, cut_note.data);
        }
    }
    buf_free(&note_buf);
    buf_free(&cut_note);

    close_object_block(&out, &has_block, block_start, block_obj_idx, &block_label, &st);

    /* Expand LINE_PURGE placeholders */
    if (st.n_purges > 0) {
        size_t ph_len = strlen(PURGE_PLACEHOLDER);
        for (size_t i = 0; i < out.count; i++) {
            if (strncmp(out.items[i], PURGE_PLACEHOLDER, ph_len) == 0) {
                int pidx = atoi(out.items[i] + ph_len);
                if (pidx >= 0 && pidx < st.n_purges) {
                    Buf pnote;
                    buf_init(&pnote, 64);
                    bool a_used = false;
                    char *expanded = expand_purge_line(&st.purges[pidx], &opts, &st, &pnote, &a_used);
                    free(out.items[i]);
                    out.items[i] = expanded;
                    if (pnote.len > 0) add_note(&notes, 0, pnote.data);
                    else if (a_used) st.a_used = true;
                    buf_free(&pnote);
                }
            }
        }
    }

    if (!st.has_end) {
        if (st.ve && st.ve_q != 0.0) {
            Buf vz;
            buf_init(&vz, 64);
            buf_ve_line(&vz, 0.0, "the end: no extrusion");
            out_lines_push_owned(&out, vz.data);
        }
        static const char m2_end[] = "M2  ; [added: LinuxCNC needs a program end]";
        out_lines_push_copy(&out, m2_end, sizeof(m2_end) - 1);
    }

    /* Assemble final output with headers in exact order */
    Buf final_out;
    buf_init(&final_out, text_len + 1024);

    if (st.has_prestart) {
        static const char *step_names[5] = {"home", "tilt", "level", "mesh", "adaptive_mesh"};
        buf_puts(&final_out, PRESTART_MARKER);
        for (int s = 0; s < 5; s++) {
            if (st.prestart[s]) {
                buf_putc(&final_out, ' ');
                buf_puts(&final_out, step_names[s]);
            }
        }
        if (st.bed > 0.0 && (st.prestart[1] || st.prestart[2] || st.prestart[3] || st.prestart[4])) {
            buf_puts(&final_out, " bed=");
            buf_fmt_num(&final_out, st.bed);
        }
        buf_putc(&final_out, '\n');
    }
    if (st.n_objects > 0 || st.uses_m600 || st.a_total != 0.0 || st.a_used) {
        buf_puts(&final_out, A_CLEAR_LINE);
        buf_putc(&final_out, '\n');
        buf_puts(&final_out, A_ZERO_LINE);
        buf_putc(&final_out, '\n');
    }
    if (st.has_bounds) {
        buf_puts(&final_out, BOUNDS_MARKER);
        for (int k = 0; k < 4; k++) {
            buf_putc(&final_out, ' ');
            buf_fmt_num(&final_out, st.bounds[k]);
        }
        buf_putc(&final_out, '\n');
    }
    if (st.n_objects > 0) {
        buf_puts(&final_out, OBJECTS_MARKER);
        buf_puts(&final_out, " [");
        for (int k = 0; k < st.n_objects; k++) {
            if (k > 0) buf_puts(&final_out, ", ");
            buf_json_str(&final_out, (Str){st.objects[k], strlen(st.objects[k])});
        }
        buf_puts(&final_out, "]\n");
    }
    if (st.filament > 0.0) {
        char fbuf[64];
        snprintf(fbuf, sizeof(fbuf), "%s %.1f\n", FILAMENT_MARKER, st.filament);
        buf_puts(&final_out, fbuf);
    }
    if (st.ve) {
        buf_puts(&final_out, VE_MARKER);
        buf_putc(&final_out, '\n');
        char vbuf[80];
        snprintf(vbuf, sizeof(vbuf), "M68 E%d Q0  ; [velocity extrusion: the ratio starts at 0]\n", VE_AOUT);
        buf_puts(&final_out, vbuf);
    }

    for (size_t i = 0; i < out.count; i++) {
        buf_puts(&final_out, out.items[i]);
        buf_putc(&final_out, '\n');
    }

    /* Cleanup */
    for (int k = 0; k < st.n_objects; k++) free(st.objects[k]);
    for (int k = 0; k < st.n_purges; k++) free(st.purges[k].source);
    free(st.purges);
    out_lines_free(&out);
    if (did_merge) merge_output_free(&mo);
    free(source.items);

    if (final_out.oom || notes.oom) {
        buf_free(&final_out);
        buf_free(&notes);
        return -1;
    }

    *out_text = final_out.data;
    *out_text_len = final_out.len;
    *out_notes = notes.data;
    *out_notes_len = notes.len;
    return 0;
}

/*
 * Standalone path_merge entry point for direct core.path_merge.merge_short_moves() calls.
 * Outputs a packed text buffer:
 *   "D <idx>\n" for each dropped line index
 *   "R <idx> <replacement>\n" for each replaced line
 */
int gcode_merge_short_moves(
    const char *text, size_t text_len, double tolerance,
    char **out_ops, size_t *out_ops_len
) {
    LineList source;
    if (!split_input_lines(text, text_len, &source)) return -1;

    MergeOutput mo;
    memset(&mo, 0, sizeof(mo));
    if (!run_merge_short_moves(&source, tolerance, &mo)) {
        free(source.items);
        return -1;
    }

    Buf ops;
    buf_init(&ops, 1024);
    char ibuf[32];
    for (size_t i = 0; i < mo.nlines; i++) {
        if (mo.dropped[i]) {
            snprintf(ibuf, sizeof(ibuf), "D %zu\n", i);
            buf_puts(&ops, ibuf);
        } else if (mo.replaced[i]) {
            snprintf(ibuf, sizeof(ibuf), "R %zu ", i);
            buf_puts(&ops, ibuf);
            buf_puts(&ops, mo.replaced[i]);
            buf_putc(&ops, '\n');
        }
    }

    merge_output_free(&mo);
    free(source.items);
    if (ops.oom) {
        buf_free(&ops);
        return -1;
    }
    *out_ops = ops.data;
    *out_ops_len = ops.len;
    return 0;
}
