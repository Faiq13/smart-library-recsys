# SmartPustaka Design System Specification

Dokumen ini mendefinisikan sistem desain antarmuka **SmartPustaka** pada stack **FastAPI + Jinja2 + Tailwind CSS**. Seluruh keputusan visual diturunkan langsung dari dunia ruang baca perpustakaan universitas, mengikuti proses redline sembilan tahap (*unslop* oleh Damir Sokolovsky, [@heydamir](https://x.com/heydamir), CC BY 4.0).

---

## 1. Arah Desain (Direction)

- **Product:** Aplikasi perpustakaan kampus untuk menelusuri katalog koleksi, mengelola sirkulasi peminjaman serta denda, dan menguji rekomendasi buku berbasis kemiripan TF-IDF.
- **Character:** Calm, scholarly, exact (tenang, akademis, presisi).
- **World:** Ruang baca perpustakaan universitas: kertas katalog hangat (`#F7F4EE`), meja kerja arsip (`#F1ECE3`), tinta cetak gelap (`#1F1B16`), dan satu aksen hijau zamrud sampul referensi (`#006B54`).
- **Moments:**
  1. Kartu indeks pustaka beserta pratinjau skor kemiripan TF-IDF langsung dari SQLite pada beranda (`/`), ditambah lembar monograf berpunggung kain (*cloth spine*) pada katalog (`/katalog` dan `/katalog/{id}`).
  2. Grafik utama distribusi peminjaman per kategori di `/analytics/laporan` dengan satu sorotan zamrud pada kategori tertinggi di atas batang netral bertingkat, dipasangkan dengan *stacked share bar* proporsi sirkulasi.
- **Signature:** Nomor panggil katalog monospasi bergaris indeks tipis (`.sp-call-no` dan `.sp-call-tag`, contoh `KAT·040`, `FR·05`, `INDX·SP`).
- **Design Dials:** `ENERGY: 1 (Calm)` · `RHYTHM: 2 (Structured with focal breaks)` · `MOTION: 1 (Named hover, press, and focus feedback, respects prefers-reduced-motion)`.

---

## 2. Palet Warna, Botanical Frosted Glass & Token Semantik

Permukaan aplikasi menggunakan sistem **High-Contrast Botanical Glass UI**: latar gradien lembut statis bernuansa *warm-ivory* ke *soft-sage* (`linear-gradient(135deg, #F4F1EA 0%, #EAEFE9 52%, #F3EFE6 100%)` dengan dua *radial soft glow* `#DCECE5` dan `#EFE6D5` di sudut berlawanan, `background-attachment: fixed`) serta permukaan kaca buram berketebalan terukur agar kontras teks WCAG AA tetap tajam.

| Peran | CSS Variable / Kelas | Nilai | Rasio Kontras & Fungsi |
| :--- | :--- | :--- | :--- |
| **Ambient Backdrop** | `body` | `#F4F1EA` → `#EAEFE9` → `#F3EFE6` | Latar gradien statis dengan dua radial soft glow `#DCECE5` & `#EFE6D5` |
| **Sidebar Glass** | `.sp-sidebar` | `rgba(246, 243, 236, 0.76)` + `blur(18px) saturate(140%)` | Panel navigasi kiri dengan garis batas `rgba(31, 27, 22, 0.08)` |
| **Topbar Glass** | `.sp-topbar` | `rgba(250, 248, 243, 0.72)` + `blur(16px) saturate(140%)` | Bilah atas dengan garis batas `rgba(31, 27, 22, 0.08)` |
| **Card Glass** | `.sp-card` / `.sp-panel` | `rgba(255, 255, 255, 0.68)` + `blur(14px) saturate(135%)` | Kartu data dengan `border: rgba(255,255,255,0.75)` & `outline: rgba(31,27,22,0.07)` |
| **Dense Glass** | `.sp-card-solid` / `.sp-monograph-header` | `rgba(255, 255, 255, 0.82)` + `blur(10px)` | Permukaan kaca lebih pekat untuk tabel, sinopsis, dan angka |
| **Input Glass** | `.sp-input` / `.sp-select` | `rgba(255, 255, 255, 0.78)` + `blur(8px)` | Bidang formulir dengan batas `rgba(31, 27, 22, 0.12)` |
| **Glass Fallback** | `@supports not (backdrop-filter: blur(1px))` | `rgba(255, 255, 255, 0.96)` | Fallback solid kontras tinggi untuk browser tanpa `backdrop-filter` |
| **Primary Text** | `--sp-ink` | `#1F1B16` | Teks utama dan angka KPI (14.5:1 di atas `#F7F4EE`) |
| **Secondary Text** | `--sp-secondary` | `#5E554A` | Subjudul, label formulir, dan deskripsi (6.6:1 di atas `#F7F4EE`) |
| **Muted Text & Icons** | `--sp-muted` | `#70675C` | Metadata waktu, nomor panggil, dan ikon (4.9:1 di atas `#F7F4EE`) |
| **Primary Accent** | `--sp-accent` | `#006B54` | Satu-satunya aksen krom untuk CTA utama, fokus, dan bar teratas (6.38:1 terhadap putih) |
| **Accent Hover** | `--sp-accent-hover` | `#005541` | State hover pada tombol primer dan batang grafik utama |

Warna semantik hanya digunakan untuk menyampaikan makna status melalui titik indikator 6px (`.sp-dot`) dan teks kontras tinggi:
- **Positive (`Tersedia`, `Dikembalikan`):** Dot `#16A34A` · Text `#166534`
- **Warning (`Menunggu`):** Dot `#D97706` · Text `#92400E`
- **Danger (`Habis`, `Melewati jatuh tempo`, `Ditolak`):** Dot `#DC2626` · Text `#991B1B`

---

## 3. Tipografi & Hirarki

Hirarki dibangun dari ukuran dan tiga peran warna teks, menggunakan bobot `400` dan `500` tanpa huruf kapital berjarak lebar (*wide-tracked uppercase*) pada label maupun header tabel.

- **Interface Sans:** `'Instrument Sans', system-ui, -apple-system, sans-serif` (`400`, `500`, `600`).
- **Editorial Display Serif:** `'Newsreader', Georgia, serif` (`400`, `500`, `letter-spacing: -0.02em`) khusus judul utama beranda, judul buku pada lembar detail monograf, dan panel kartu baca autentikasi.
- **Data & Call-Number Mono:** `'JetBrains Mono', ui-monospace, monospace` (`400`, `500`, `font-variant-numeric: tabular-nums`) untuk seluruh angka KPI, nomor panggil `KAT·040`, skor kosinus, rasio stok, tanggal, dan nominal Rupiah.

---

## 4. Skala Spasi 4px & Geometri Radius Bersarang

- **App Shell:** Sidebar tetap `256px` (`w-64`), baris navigasi padat `36px` pada desktop (`44px` pada layar sentuh mobile), jarak antarbaris `4px`, jarak antarseksi navigasi `24px` di atas dan `8px` di bawah label grup. Topbar setinggi `56px` dan kontainer konten maksimum `1440px` (`px-6 py-8 lg:px-8`).
- **Nested Radius:**
  - Panel utama & hero (`.sp-panel`): `16px`
  - Kartu konten & tabel (`.sp-card`): `12px`
  - Kontrol, input, tombol, baris navigasi, & header monograf: `8px`
  - Tombol tabel ringkas (`.sp-btn-sm`) & tag kecil: `6px`
  - Slip kode katalog (`.sp-call-tag`) & meter progres: `4px`
- **Stat Cards:** Hanya memuat label ringkas, angka utama `28px` bertabular seragam dalam warna tinta primer, dan satu baris pembanding kontekstual tanpa kotak ikon dekoratif.
- **Motion:** Satu kurva `cubic-bezier(0.22, 1, 0.36, 1)` berdurasi `120ms`–`200ms` khusus pada properti warna, latar, batas, dan tekan tombol (`scale(0.98)`), dengan dukungan penuh `prefers-reduced-motion: reduce`.
