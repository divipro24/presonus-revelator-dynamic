/*
 * Mic Control voice shifter: a LADSPA plugin that moves the pitch and the formants (the "body"
 * of the voice) independently, for the voices of "Микрофон (с эффектами)".
 *
 * Moving both by the same amount gives a chipmunk or a monster; a believable other voice needs
 * the pitch moved much more than the formants. The work is done by the live shifter of Rubber Band
 * (librubberband 4). The library is loaded at run time: if it is missing, the plugin still loads
 * and passes the voice through unchanged, so the processing chain never fails to start because
 * of it.
 *
 * With both shifts at 0 the plugin passes the voice through and the shifter rests: it costs about
 * 3 % of a CPU core, and Mic Control sets 0/0 whenever the shifted voice is not heard.
 *
 * Build: cc -O2 -fPIC -shared -o mic_control_voice.so voice_shift.c -lm
 */
#include <dlfcn.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>

/* ---- LADSPA 1.1 (the system has no ladspa.h) ---------------------------------------------- */

typedef float LADSPA_Data;
typedef void *LADSPA_Handle;
typedef int LADSPA_PortDescriptor;

#define LADSPA_PROPERTY_HARD_RT_CAPABLE 0x4
#define LADSPA_PORT_INPUT   0x1
#define LADSPA_PORT_OUTPUT  0x2
#define LADSPA_PORT_CONTROL 0x4
#define LADSPA_PORT_AUDIO   0x8
#define LADSPA_HINT_BOUNDED_BELOW 0x1
#define LADSPA_HINT_BOUNDED_ABOVE 0x2
#define LADSPA_HINT_DEFAULT_0     0x200

typedef struct {
    int HintDescriptor;
    LADSPA_Data LowerBound;
    LADSPA_Data UpperBound;
} LADSPA_PortRangeHint;

typedef struct LADSPA_Descriptor {
    unsigned long UniqueID;
    const char *Label;
    int Properties;
    const char *Name;
    const char *Maker;
    const char *Copyright;
    unsigned long PortCount;
    const LADSPA_PortDescriptor *PortDescriptors;
    const char *const *PortNames;
    const LADSPA_PortRangeHint *PortRangeHints;
    void *ImplementationData;
    LADSPA_Handle (*instantiate)(const struct LADSPA_Descriptor *, unsigned long);
    void (*connect_port)(LADSPA_Handle, unsigned long, LADSPA_Data *);
    void (*activate)(LADSPA_Handle);
    void (*run)(LADSPA_Handle, unsigned long);
    void (*run_adding)(LADSPA_Handle, unsigned long);
    void (*set_run_adding_gain)(LADSPA_Handle, LADSPA_Data);
    void (*deactivate)(LADSPA_Handle);
    void (*cleanup)(LADSPA_Handle);
} LADSPA_Descriptor;

/* ---- Rubber Band live shifter, C API of librubberband 4 (rubberband-c.h) ------------------- */

typedef void *RBLive;
#define RB_LIVE_FORMANT_PRESERVED 0x01000000

static struct {
    int tried, ok;
    RBLive (*create)(unsigned int rate, unsigned int channels, int options);
    void (*destroy)(RBLive);
    void (*reset)(RBLive);
    void (*set_pitch)(RBLive, double);
    void (*set_formant)(RBLive, double);
    unsigned int (*block_size)(RBLive);
    unsigned int (*start_delay)(RBLive);
    void (*shift)(RBLive, const float *const *in, float *const *out);
} rb;

static void rb_load(void)
{
    if (rb.tried)
        return;
    rb.tried = 1;
    void *lib = dlopen("librubberband.so.3", RTLD_NOW | RTLD_LOCAL);
    if (!lib)
        return;
    *(void **)&rb.create = dlsym(lib, "rubberband_live_new");
    *(void **)&rb.destroy = dlsym(lib, "rubberband_live_delete");
    *(void **)&rb.reset = dlsym(lib, "rubberband_live_reset");
    *(void **)&rb.set_pitch = dlsym(lib, "rubberband_live_set_pitch_scale");
    *(void **)&rb.set_formant = dlsym(lib, "rubberband_live_set_formant_scale");
    *(void **)&rb.block_size = dlsym(lib, "rubberband_live_get_block_size");
    *(void **)&rb.start_delay = dlsym(lib, "rubberband_live_get_start_delay");
    *(void **)&rb.shift = dlsym(lib, "rubberband_live_shift");
    rb.ok = rb.create && rb.destroy && rb.reset && rb.set_pitch && rb.set_formant && rb.block_size
            && rb.start_delay && rb.shift;
}

/* ---- the plugin ----------------------------------------------------------------------------- */

enum { P_PITCH, P_FORMANT, P_IN, P_OUT, P_LATENCY, P_COUNT };

typedef struct {
    LADSPA_Data *port[P_COUNT];
    RBLive st;                  /* NULL: pass the voice through */
    unsigned int bs;            /* the shifter works in blocks of exactly this many samples */
    float *inbuf, *outblk;      /* one block in, one block out */
    float *ring;                /* output FIFO, so any run() size gets output every time */
    unsigned int cap, rd, wr, fill;
    float pitch, formant;       /* values the shifter was last given */
    float latency;
    int idle;                   /* both shifts 0: passing the voice through, the shifter rests */
} Voice;

static float clampf(float v, float lo, float hi)
{
    return v < lo ? lo : v > hi ? hi : v;
}

static void cleanup(LADSPA_Handle h)
{
    Voice *v = h;
    if (v->st)
        rb.destroy(v->st);
    free(v->inbuf);
    free(v->outblk);
    free(v->ring);
    free(v);
}

static LADSPA_Handle instantiate(const LADSPA_Descriptor *d, unsigned long rate)
{
    (void)d;
    Voice *v = calloc(1, sizeof *v);
    if (!v)
        return NULL;
    v->pitch = v->formant = NAN;
    rb_load();
    if (rb.ok)
        v->st = rb.create((unsigned int)rate, 1, RB_LIVE_FORMANT_PRESERVED);
    if (v->st) {
        v->bs = rb.block_size(v->st);
        v->cap = 2 * v->bs + 1;
        v->inbuf = calloc(v->bs, sizeof(float));
        v->outblk = calloc(v->bs, sizeof(float));
        v->ring = calloc(v->cap, sizeof(float));
        if (!v->bs || !v->inbuf || !v->outblk || !v->ring) {
            rb.destroy(v->st);
            v->st = NULL;
        } else {
            v->latency = (float)(rb.start_delay(v->st) + v->bs);
        }
    }
    return v;
}

static void connect_port(LADSPA_Handle h, unsigned long port, LADSPA_Data *data)
{
    if (port < P_COUNT)
        ((Voice *)h)->port[port] = data;
}

/* Start from silence: nothing left of the voice from before. */
static void restart(Voice *v)
{
    rb.reset(v->st);
    v->pitch = v->formant = NAN;
    memset(v->ring, 0, v->cap * sizeof(float));
    v->fill = 0;
    v->rd = 0;
    v->wr = v->bs;              /* one block of silence ahead: output is always there to give */
}

static void activate(LADSPA_Handle h)
{
    Voice *v = h;
    if (!v->st)
        return;
    restart(v);
    v->idle = 0;
}

static void run(LADSPA_Handle h, unsigned long n)
{
    Voice *v = h;
    const LADSPA_Data *in = v->port[P_IN];
    LADSPA_Data *out = v->port[P_OUT];
    if (v->port[P_LATENCY])
        *v->port[P_LATENCY] = v->st ? v->latency : 0.0f;
    float pitch = v->port[P_PITCH] ? clampf(*v->port[P_PITCH], -12.0f, 12.0f) : 0.0f;
    float formant = v->port[P_FORMANT] ? clampf(*v->port[P_FORMANT], -12.0f, 12.0f) : 0.0f;
    if (!v->st || (pitch == 0.0f && formant == 0.0f)) {
        v->idle = 1;
        if (in != out)
            memmove(out, in, n * sizeof(LADSPA_Data));
        return;
    }
    if (v->idle) {
        /* Waking up: start from silence, so nothing of the voice from before the rest comes out
           (the output jumps from the plain voice to the shifted one anyway). */
        restart(v);
        v->idle = 0;
    }
    if (pitch != v->pitch || formant != v->formant) {
        /* Rubber Band's formant scale is relative to the shifted pitch: 1/pitch keeps the formants
           where they were, 1.0 moves them along with the pitch. */
        rb.set_pitch(v->st, pow(2.0, pitch / 12.0));
        rb.set_formant(v->st, pow(2.0, (formant - pitch) / 12.0));
        v->pitch = pitch;
        v->formant = formant;
    }
    for (unsigned long i = 0; i < n; i++) {
        v->inbuf[v->fill++] = in[i];            /* read before out[i] is written: in may be out */
        if (v->fill == v->bs) {
            const float *ip[1] = {v->inbuf};
            float *op[1] = {v->outblk};
            rb.shift(v->st, ip, op);
            for (unsigned int k = 0; k < v->bs; k++) {
                v->ring[v->wr] = v->outblk[k];
                v->wr = (v->wr + 1) % v->cap;
            }
            v->fill = 0;
        }
        out[i] = v->ring[v->rd];
        v->rd = (v->rd + 1) % v->cap;
    }
}

static const LADSPA_PortDescriptor port_desc[P_COUNT] = {
    LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL,
    LADSPA_PORT_INPUT | LADSPA_PORT_CONTROL,
    LADSPA_PORT_INPUT | LADSPA_PORT_AUDIO,
    LADSPA_PORT_OUTPUT | LADSPA_PORT_AUDIO,
    LADSPA_PORT_OUTPUT | LADSPA_PORT_CONTROL,
};
static const char *const port_names[P_COUNT] = {
    "Pitch (semitones)", "Formant (semitones)", "Input", "Output", "latency",
};
static const LADSPA_PortRangeHint port_hints[P_COUNT] = {
    {LADSPA_HINT_BOUNDED_BELOW | LADSPA_HINT_BOUNDED_ABOVE | LADSPA_HINT_DEFAULT_0, -12.0f, 12.0f},
    {LADSPA_HINT_BOUNDED_BELOW | LADSPA_HINT_BOUNDED_ABOVE | LADSPA_HINT_DEFAULT_0, -12.0f, 12.0f},
    {0, 0.0f, 0.0f},
    {0, 0.0f, 0.0f},
    {0, 0.0f, 0.0f},
};

static const LADSPA_Descriptor descriptor = {
    .UniqueID = 7353,
    .Label = "micControlVoice",
    .Properties = LADSPA_PROPERTY_HARD_RT_CAPABLE,
    .Name = "Mic Control voice shifter (pitch and formants apart)",
    .Maker = "Mic Control",
    .Copyright = "None",
    .PortCount = P_COUNT,
    .PortDescriptors = port_desc,
    .PortNames = port_names,
    .PortRangeHints = port_hints,
    .instantiate = instantiate,
    .connect_port = connect_port,
    .activate = activate,
    .run = run,
    .cleanup = cleanup,
};

const LADSPA_Descriptor *ladspa_descriptor(unsigned long index)
{
    return index == 0 ? &descriptor : NULL;
}
