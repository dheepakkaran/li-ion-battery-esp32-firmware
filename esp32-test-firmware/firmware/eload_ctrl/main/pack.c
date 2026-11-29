#include "pack.h"
#include <math.h>

// OCV per cell vs SOC. 19-63 % from Project 1 rest voltages (pack / 4); top from the CV point (4.38 V at 86 %)
// and 4.40 V peak; the low end follows the Project 1 per-cell discharge (healthy cells ~3.52 V at a shown 12 %),
// with a generic Li-ion knee below 5 %.
static const float SOC_T[] = {0.00f, 0.02f, 0.05f, 0.10f, 0.15f, 0.19f, 0.35f, 0.50f, 0.63f, 0.86f, 1.00f};
static const float OCV_T[] = {3.00f, 3.30f, 3.45f, 3.54f, 3.60f, 3.66f, 3.68f, 3.78f, 3.89f, 4.20f, 4.38f};
#define NT (sizeof(SOC_T) / sizeof(SOC_T[0]))

float cell_ocv(float soc) {
    if (soc <= SOC_T[0]) return OCV_T[0] - (SOC_T[0] - soc) * 10.0f;   // steep below empty
    if (soc >= SOC_T[NT - 1]) return OCV_T[NT - 1];
    for (unsigned k = 1; k < NT; k++) {
        if (soc <= SOC_T[k]) {
            float f = (soc - SOC_T[k - 1]) / (SOC_T[k] - SOC_T[k - 1]);
            return OCV_T[k - 1] + f * (OCV_T[k] - OCV_T[k - 1]);
        }
    }
    return OCV_T[NT - 1];
}

void pack_init(pack_t *p, float soc0) {
    // fast R per cell from Project 1 EC data (mOhm): 74, 57, 84, 60 -> split 75 % R0 / 25 % R1 (tau1 2 s);
    // slow branch R2 = 40 % of fast (tau2 30 s), from the 60 s vs 3-7 s pack resistance ratio in Project 1.
    const float rfast[PACK_CELLS] = {0.074f, 0.057f, 0.084f, 0.060f};
    const float cap[PACK_CELLS] = {2.79f, 2.79f, 2.45f, 2.79f};   // pack 41.24 Wh / 14.8 V; cell 3 assumed -12 %
    for (int k = 0; k < PACK_CELLS; k++) {
        cell_t *c = &p->c[k];
        c->cap_ah = cap[k];
        c->soc = soc0;
        c->r0 = 0.75f * rfast[k];
        c->r1 = 0.25f * rfast[k];
        c->c1 = 2.0f / c->r1;
        c->r2 = 0.40f * rfast[k];
        c->c2 = 30.0f / c->r2;
        c->v1 = c->v2 = 0;
    }
    p->cutoff_v = 3.0f;
    p->tripped = false;
    p->tripped_cell = -1;
}

// resistance grows at low SOC (Project 1: +41 % fast at 19 % vs 35 %)
static float r_scale(float soc) { return soc > 0.35f ? 1.0f : 1.0f + 1.2f * (0.35f - soc); }

float cell_v(const cell_t *c, float i) { return cell_ocv(c->soc) - i * c->r0 * r_scale(c->soc) - c->v1 - c->v2; }

float pack_v(const pack_t *p, float i) {
    if (p->tripped) return 0.0f;
    float v = 0;
    for (int k = 0; k < PACK_CELLS; k++) v += cell_v(&p->c[k], i);
    return v;
}

float pack_step(pack_t *p, float i, float dt) {
    if (p->tripped) return 0.0f;
    for (int k = 0; k < PACK_CELLS; k++) {
        cell_t *c = &p->c[k];
        float s = r_scale(c->soc);
        c->soc -= i * dt / (3600.0f * c->cap_ah);
        c->v1 += dt * (i - c->v1 / (c->r1 * s)) / c->c1;
        c->v2 += dt * (i - c->v2 / (c->r2 * s)) / c->c2;
        if (cell_v(c, i) < p->cutoff_v) {
            p->tripped = true;
            p->tripped_cell = k;
        }
    }
    return pack_v(p, i);
}

float pack_r_fast_true(const pack_t *p) {
    float r = 0;
    for (int k = 0; k < PACK_CELLS; k++) r += p->c[k].r0 * r_scale(p->c[k].soc);
    return r;
}

float pack_r_10s_true(const pack_t *p) {
    float r = 0;
    for (int k = 0; k < PACK_CELLS; k++) {
        const cell_t *c = &p->c[k];
        float s = r_scale(c->soc);
        r += s * (c->r0 + c->r1 * (1 - expf(-10.0f / (c->r1 * s * c->c1))) + c->r2 * (1 - expf(-10.0f / (c->r2 * s * c->c2))));
    }
    return r;
}
