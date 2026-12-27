# `banner_service.py` — Complete Hinglish Guide + Color/Font Tool Strategy

**Source Code**: [app/services/banner_service.py](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/app/services/banner_service.py)  
**Related Schemas**: [app/schemas/banner_schemas.py](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/app/schemas/banner_schemas.py) | [app/models/job_banner.py](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/app/models/job_banner.py)  
**Philosophy**: `ponytail` (zero hardcoding, minimum calls) + `brainstorming`

---

## 1. High-Level Picture: Ye File Karti Kya Hai?

`banner_service.py` ek job ke liye **2 alag images (`1200x630`)** banati hai aur unhe compressed WebP format me **Appwrite** ke 2 GB free-tier bucket me upload karti hai:

```text
Job Details + Optional Logo / Color / Font
        │
        ├──► Asset A: Dashboard Card Banner (Pillow ONLY, ~20ms, NO "Apply Now" button)
        │        └─► Appwrite virtual folder: banners/
        │
        └──► Asset B: Social Media Post Image (Cloudflare FLUX.2 + Pillow Overlay)
                 └─► Appwrite virtual folder: social/
```

---

## 2. Har Section Ka Step-by-Step Hinglish Walkthrough

### A. Constants & Dataclasses
* **`BANNER_WIDTH = 1200`, `BANNER_HEIGHT = 630`**: LinkedIn / X / OpenGraph standard size.
* **`_GOOGLE_FONTS_CSS_URL`, `_ALLOWED_FONT_HOST`, `_FONT_FETCH_TIMEOUT`, `_MAX_FONT_BYTES`**:
  * Repo me `.ttf` files ya OS folders (`C:/Windows/Fonts`) use karne ke bajaye direct Google Fonts CSS2 API se `.ttf` bytes fetch hote hain.
  * Security guards: sirf `https://fonts.gstatic.com` allowlist (SSRF protection), max **`2 MB` per file**, **`5.0s` timeout**.
* **`_LEGACY_TTF_UA = "Mozilla/5.0"`**: Google Fonts ko modern Chrome UA dene par `.woff2` milta hai (jo Pillow reliably nahi padhta); `"Mozilla/5.0"` bhejne par seedha **`.ttf` URLs** milte hain!
* **`_FONT_TEMP_DIR = Path(tempfile.gettempdir()) / "roozgar_fonts"`**: L2 persistent temp cache (Git repo bilkul clean rehta hai!).
* **`_RANDOM_GOOGLE_FONTS`**: `Skip` flow ke liye curated open-source Google Fonts (`"Inter"`, `"Poppins"`, `"DM Sans"`, `"Outfit"`, `"Space Grotesk"`).
* **`_FONT_MEMORY_CACHE`**: L1 in-memory dict `{slug: (regular_bytes, bold_bytes)}` taaki repeat renders par disk/network call zero ho.
* **`FontResolution`**, **`ColorResolution`**: Sirf value hi nahi, balki **`notice`** bhi return karte hain (e.g. agar proprietary font `"Google Sans"` Google Fonts par nahi mila ya `#FFFFFF` ko contrast ke liye adjust kiya gaya — taaki AI agent user ko sach bataye, silent jhooth na bole!).
* **`BannerRenderResult`** & **`SocialRenderResult`**: Final PNG bytes + resolved `primary_color` + `font_family` + notices. `SocialRenderResult` me **`raw_scene_bytes`** bhi rehta hai taaki baad me color/font badalne par Cloudflare dobara call na karna pade!

---

### B. Color Engine (Zero Hardcoding!)
1. **`parse_hex_color(value)`**: Regex se `#RGB` (jaise `#0F8`) ya `#RRGGBB` (jaise `#4285F4`) ko `(R, G, B)` tuple me todta hai.
2. **`_random_accent_rgb()`**: Jab user `Skip` bole ya color na de, toh Python stdlib `colorsys.hsv_to_rgb(...)` se ek balanced, vibrant random accent color banata hai — koi hardcoded color list nahi!
3. **`_relative_luminance(rgb)` & `contrast_text_color(bg_rgb)`**:
   * **WCAG Math**: `L = (0.2126*R + 0.7152*G + 0.0722*B) / 255`
   * Light background (`L > 0.58`) par **dark text `(15, 23, 42)`**, aur dark background par **white text `(255, 255, 255)`** lagata hai.
4. **`resolve_brand_color(brand_color)`**:
   * Valid hex diya → agar bahut bright (`L > 0.82`, e.g. `#FFFFFF`) toh dark slate ke sath blend karke readable banata hai + `notice` deta hai.
   * Bahut dark (`L < 0.08`, e.g. `#000000`) toh halka grey ke sath blend karke visible banata hai + `notice` deta hai.
   * Invalid/missing → random HSV accent pick karta hai.

---

### C. Direct Google Fonts Engine (Zero Repo Bloat, Zero OS Dependency!)
Ab na `app/assets/fonts/` me `.ttf` rakhne ka jhamela hai, na `C:/Windows/Fonts` par dependency — **Windows aur Linux Docker dono par exact same font!**

1. **`_font_slug(family)`**: Font name ko safe lowercase slug banata hai (`"Space Grotesk"` → `"space_grotesk"`). Non-alphanumeric characters strip karta hai taaki **path traversal** (`../../etc/passwd`) kabhi na ho.
2. **`_parse_google_font_urls(css_text)`**:
   * CSS2 ke `@font-face` blocks me se `font-weight` (`400` Regular, `700` Bold) aur `.ttf`/`.otf` URLs nikaalta hai.
   * **SSRF Guard**: Sirf `https://` + `fonts.gstatic.com` URLs hi allow karta hai; baaki sab ignore.
3. **2-Level Caching (`_read_temp_font_pair` & `_write_temp_font_pair`)**:
   * **L1 Cache (`_FONT_MEMORY_CACHE`)**: Same worker process me instant RAM hit (~0ms, 0 network/disk I/O).
   * **L2 Cache (`_FONT_TEMP_DIR`)**: Server restart ke baad bhi OS temp directory (`roozgar_fonts/<slug>_400.ttf` & `_700.ttf`) se non-blocking `asyncio.to_thread` read — repeat download zero!
4. **`_download_google_font_pair(family)`** *(async)*:
   * L1 check → L2 check → miss hone par `httpx.AsyncClient(timeout=5.0, headers={"User-Agent": "Mozilla/5.0"})` se Google Fonts CSS2 + `400`/`700` `.ttf` bytes download karta hai.
   * `2 MB` size limit enforce karta hai; bold URL missing/fail hone par regular bytes reuse karta hai.
   * Successful pair ko L1 + L2 dono me cache kar deta hai.
5. **`resolve_font(requested_font)`** *(async)*:
   * `None`/empty (`Skip` flow) → `_RANDOM_GOOGLE_FONTS` me se random pick.
   * Exact Google Font download ho gaya → `FontResolution(family_used=target, notice=None)`.
   * Proprietary/typo font (`"Google Sans"`, `"Circular"`) nahi mila → automatic **`"Inter"`** fallback + honest `notice`!
   * Internet/Google Fonts offline → `family_used="Default"` (`regular_bytes=None`) + honest `notice`.
6. **`load_font(size, bold, font_res)`**:
   * Downloaded `.ttf` bytes ko **`ImageFont.truetype(io.BytesIO(raw), size)`** se seedha memory se load karta hai (zero filesystem lock, cross-platform). Fail hone par `ImageFont.load_default(size=size)`.

---

### D. Pillow Drawing Helpers
* **`create_diagonal_gradient(...)`**: Purane `pillow_test.py` me `1200x630 = 7.5 lakh` pixels ka slow Python loop tha (~300ms). Ab sirf **`2x2` tiny image** bana kar `BILINEAR` resize karte hain — **~1ms me smooth gradient!**
* **`wrap_text(...)`**: Lambe job titles ko card width ke andar **max 2 lines** me todta hai aur zarurat padne par `...` lagata hai.
* **`_paste_logo(...)`**: Agar `logo_bytes` aaya ho toh alpha transparency ke sath rounded thumbnail paste karta hai; agar `None` ho (ya `Skip`) toh crisp **geometric diamond icon** draw karta hai.

---

### E. AI Scene Prompt Engine (Asset B ke Liye)
1. **`expand_visual_scene(job_title, location, department, work_arrangement, brand_color_hex)`**:
   * Aapke `get_fast_llm()` router (`Groq -> Ollama -> Gemini`) ko saari job details bhejta hai.
   * Hardcoded `_MALE_HINTS` ya 20-industry attire list ki jagah LLM khud:
     * Typos fix karta hai (`"Delhivery"` → `"Delivery"`).
     * Explicit gender title me ho toh wahi rakhta hai, warna natural Indian man/woman pick karta hai.
     * Sirf **1 matching industry** ke kapde, objects, active action, aur colorful environment describe karta hai (concept bleeding zero!).
   * LLM offline ho toh ek chhota generic fallback line use hota hai.
2. **`build_social_prompt(...)`**: Photography cues (`Canon EOS R5, 85mm f/2.0`, rule of thirds, right half working subject, softly blurred left half for text, warm daylight, **no text/signs/banners/placards/watermarks**) add karta hai.

---

### F. Rendering Methods (`BannerService`)
1. **`render_dashboard_banner_sync(...)` *(Asset A)***:
   * Dark brand-tinted gradient + glow orbs + frosted card container + `WE'RE HIRING` pill + Logo/Company Name (top-right) + 2-line wrapped Job Title + vector-dot Location/Salary (no `□` emoji boxes!) + max 5 wrapping skill pills + subtle bottom hint line (**NO `"Apply Now"` button**).
2. **`render_social_overlay_sync(...)` *(Asset B)***:
   * Cloudflare scene ko upper-center crop (`centering=(0.5, 0.3)`) karta hai taaki chehra na kate.
   * Left side par dark scrim aur **right side par light scrim (`[210, 12, 225, 48]`)** lagata hai taaki person & colors vibrant rahen.
   * Left accent bar + `WE ARE HIRING` pill + Logo + Company Name + Job Title + emerald dot Location draw karta hai.
3. **`_fetch_cloudflare_scene(prompt)`**:
   * Async `httpx.AsyncClient(timeout=60.0)` call.
   * **`flux-2`** models ke liye **`multipart/form-data`** (`prompt`, `width="1024"`, `height="576"`, **NO `steps`**) bhejta hai.
   * Koi bhi error/timeout/500 aane par `None` return karta hai taaki **Asset A banner kabhi crash na ho**.
4. **Smart Partial Re-Render (`cached_scene_bytes`)**:
   * Agar user preview dekh kar bole *"color emerald kar do aur font Georgia"*, toh `cached_scene_bytes` pass karo → **0 Cloudflare API calls, 0 LLM calls**, sirf Pillow overlay dobara banega (~20ms)!
5. **`generate_job_assets(...)`**:
   * Dono assets ke liye **ek hi `shared_color`** aur **ek hi `shared_font`** (`_color_res`, `_font_res`) pehle resolve karta hai (taaki `Skip` par Asset A & B ke random colors **aur** random Google Font dono match karein aur font sirf **1 baar** fetch ho!), fir `asyncio.gather` se **parallel** generate + Appwrite upload karta hai.

---

## 3. Brainstorming Idea: Color & Font Ko `@tool` Banayein Ya Website Se Fetch Karein?

### Q1: Color aur Font ko alag `@tool` kyun nahi banate?

| Cheez | Separate `@tool` Zaroori Hai? | Optimal `ponytail` Solution |
| :--- | :---: | :--- |
| **Color (`"warm coral"` → `#FF6F61`)** | ❌ **No** | Extra tool call = **+1 LLM round-trip, +400 tokens, +0.5s latency**. LLM ko *pehle se* saare color names ka hex pata hai! Seedha `BannerToolInput.brand_color_hex` (`^#[0-9A-Fa-f]{6}$`) me LLM khud convert karke de dega. Python ka `resolve_brand_color()` sirf contrast guard chalayega. |
| **Font Fetching (`"Montserrat"`, `"Poppins"`, `"Space Grotesk"`)** | ❌ **No** | Option 1 **implemented!** `resolve_font()` seedha Google Fonts se `.ttf` bytes download karke `io.BytesIO` + L1/L2 cache me rakhta hai. Agent ko sirf font ka naam bhejna hai (ya `Skip` par auto random Google Font pick hoga). |

### Q2: Koi bhi Font Website (Google Fonts) Se Auto-Download Kar Sakte Hain? — **✅ Implemented (Option 1)!**

#### Option 1 — Direct Google Fonts Fetch + L1/L2 Cache *(Live in `banner_service.py`)*
> **Aapka sawaal bilkul sahi tha**: `C:/Windows/Fonts` (Linux Docker me nahi milenge) aur `app/assets/fonts/` (repo me `.ttf` files ka jhamela) dono ko code se hata diya gaya hai!

* **Technical Fact**: Pillow (`ImageFont.truetype`) ko direct CSS URL nahi, **`.ttf`/`.otf` bytes** chahiye hote hain — aur wo **`io.BytesIO(ttf_bytes)`** se seedha memory me load kar sakta hai (repo me 1 bhi font file store nahi hoti!).
* **Implemented Flow**:
  1. Recruiter koi bhi Google Font bole (`"Poppins"`, `"Montserrat"`, `"Playfair Display"`, `"Roboto"`) — ya `Skip` par `_RANDOM_GOOGLE_FONTS` (`Inter`, `Poppins`, `DM Sans`, `Outfit`, `Space Grotesk`) se random font pick hota hai.
  2. `_download_google_font_pair(family)` `httpx.AsyncClient` se `https://fonts.googleapis.com/css2?family=<Name>:wght@400;700&display=swap` call karta hai (`User-Agent: Mozilla/5.0` → direct **`.ttf` URLs** on `fonts.gstatic.com`!).
  3. **Safety guards**: Sirf `https://fonts.gstatic.com` allowlist (no SSRF), max `2 MB`, `5s` timeout, sanitized slug (`_font_slug`).
  4. **Zero Repeat Downloads**: L1 RAM dict (`_FONT_MEMORY_CACHE`) + L2 OS temp dir (`tempfile.gettempdir() / "roozgar_fonts"`) → repo bilkul clean rehta hai, Windows + Linux Docker dono par **exact same font** dikhta hai!
* **Real-World Limit**: Proprietary/paid fonts (`"Google Sans"`, `"Product Sans"`, `"Circular"`, `"Proxima Nova"`) Google Fonts par legally nahi milte → unke liye automatic fallback Google Fonts `"Inter"` (+ honest `font_notice`) aur offline hone par Pillow default (`family_used="Default"`)!

#### Color Strategy (Separate Search Tool Ki Zaroorat Nahi!)
* **Company URL diya hai** → Phase 3.4 **`scrape_company_branding`** tool website se hex color nikaal lega.
* **Chat me color name bola** (`"Google blue"`, `"warm coral"`, `"mint"`) → **LLM khud** `BannerToolInput.brand_color_hex` (`^#[0-9A-Fa-f]{6}$`) me convert kar dega (0 extra tool call, 0 extra tokens!).
* **`Skip` bola** → Existing `colorsys.hsv_to_rgb(...)` random vibrant accent color!

---

> **Ponytail Note**: Option 1 direct Google Fonts fetcher (`io.BytesIO` + L1/L2 cache + SSRF guard) ab [banner_service.py](file:///c:/CODER%20KA%20ADDA/Job%20Description%20Generator%20Using%20AI/app/services/banner_service.py) me **live implemented** hai aur OS font scanning (`_FONT_DIRS` / `discover_fonts()`) remove kar diya gaya hai. Offline/proprietary fallback mock tests se verify kiya gaya hai; live Google Fonts download internet-enabled env me ek baar check kar lena.
