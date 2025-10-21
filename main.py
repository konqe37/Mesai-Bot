# -*- coding: utf-8 -*-
import os
import sqlite3
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from threading import Thread

import discord
from discord import app_commands, ui
from discord.ext import commands
from flask import Flask

# ================= AYARLAR =================
# ENV'de TOKEN varsa onu kullan; yoksa alttaki sabit değere düş
TOKEN = os.getenv("TOKEN", "")
# <-- istersen buraya sabit token bırak; Railway/Render'da env'e TOKEN gir
GUILD_ID = 1424462393286725756
MESAI_CHANNEL_ID = 1424462394972962819
ADMIN_IDS = {436201535265832980, 324957217768079380}

TR_TZ = ZoneInfo("Europe/Istanbul")
DB_PATH = "mesai.sqlite3"
# ===========================================

# ============ Flask (keep-alive) ============
app = Flask(__name__)


@app.route("/", methods=["GET", "HEAD"])
def root():
    return "✅ Pilatus Mesai Botu aktif."


@app.route("/health", methods=["GET", "HEAD"])
def health():
    return "OK", 200


def run_flask():
    port = int(os.environ.get("PORT", 8080))  # Railway/Render 'PORT' verir
    print("📜 Flask routes:", app.url_map)  # debug
    app.run(host="0.0.0.0", port=port)


def keep_alive():
    Thread(target=run_flask, daemon=True).start()


# ================== Yardımcılar ======================
def fmt_dur(td: timedelta) -> str:
    total_sec = int(td.total_seconds())
    h = total_sec // 3600
    m = (total_sec % 3600) // 60
    s = total_sec % 60
    return f"{h:02d}:{m:02d}:{s:02d}"


def dt_from_iso(iso: str) -> datetime:
    return datetime.fromisoformat(iso).astimezone(TR_TZ)


# ================== DB ======================
def db_init():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS mesai (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            player_id TEXT NOT NULL,
            start_time TEXT NOT NULL,
            end_time TEXT
        )
    """)
    c.execute(
        "CREATE INDEX IF NOT EXISTS ix_user_open ON mesai(user_id, end_time)")
    conn.commit()
    conn.close()


def get_active_session(user_id: int):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute(
        "SELECT id, player_id, start_time FROM mesai WHERE user_id=? AND end_time IS NULL",
        (user_id, ))
    row = c.fetchone()
    conn.close()
    return row


def start_session(user_id: int, player_id: str):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute(
        "INSERT INTO mesai (user_id, player_id, start_time) VALUES (?, ?, ?)",
        (user_id, player_id, datetime.now(TR_TZ).isoformat()))
    conn.commit()
    conn.close()


def end_session(user_id: int):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute(
        "UPDATE mesai SET end_time=? WHERE user_id=? AND end_time IS NULL",
        (datetime.now(TR_TZ).isoformat(), user_id))
    changed = c.rowcount
    conn.commit()
    conn.close()
    return changed > 0


def get_user_sessions(user_id: int):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute(
        "SELECT id, player_id, start_time, end_time FROM mesai WHERE user_id=? ORDER BY id DESC",
        (user_id, ))
    rows = c.fetchall()
    conn.close()
    return rows


def totals_for_periods(user_id: int):
    """Bugün/Hafta/Ay/Tüm zaman toplamlarını döndürür (açık oturum dahil)."""
    rows = get_user_sessions(user_id)
    now = datetime.now(TR_TZ)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week_start = (now - timedelta(days=now.weekday())).replace(hour=0,
                                                               minute=0,
                                                               second=0,
                                                               microsecond=0)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if now.month == 12:
        next_month_start = now.replace(year=now.year + 1,
                                       month=1,
                                       day=1,
                                       hour=0,
                                       minute=0,
                                       second=0,
                                       microsecond=0)
    else:
        next_month_start = now.replace(month=now.month + 1,
                                       day=1,
                                       hour=0,
                                       minute=0,
                                       second=0,
                                       microsecond=0)

    t_today = timedelta()
    t_week = timedelta()
    t_month = timedelta()
    t_all = timedelta()

    for _, _, st_iso, en_iso in rows:
        st = dt_from_iso(st_iso)
        en = dt_from_iso(en_iso) if en_iso else now
        dur = en - st

        t_all += dur
        if st >= today_start:
            t_today += dur
        if st >= week_start:
            t_week += dur
        if month_start <= st < next_month_start:
            t_month += dur

    return t_today, t_week, t_month, t_all


# ============== Discord Bot =================
intents = discord.Intents.default()
CLIENT = commands.Bot(command_prefix="!", intents=intents)
TREE = CLIENT.tree


# ---------- Modal (Oyun ID Girişi) ----------
class MesaiIDModal(ui.Modal, title="🎮 Oyun ID Girişi"):
    oyun_id = ui.TextInput(label="Oyun / Steam / Rockstar ID",
                           placeholder="örn. 12345 veya Steam64ID")

    def __init__(self, user_id: int):
        super().__init__()
        self.user_id = user_id

    async def on_submit(self, interaction: discord.Interaction):
        user_id = self.user_id
        gid = str(self.oyun_id.value).strip()

        if not gid:
            await interaction.response.send_message("⚠️ ID boş olamaz.",
                                                    ephemeral=True)
            return

        if get_active_session(user_id):
            await interaction.response.send_message(
                "❌ Zaten aktif mesain var. Önce `/mesai cikis` yap.",
                ephemeral=True)
            return

        start_session(user_id, gid)
        now = datetime.now(TR_TZ).strftime('%d.%m.%Y %H:%M:%S %Z')
        await interaction.response.send_message(
            f"🟢 **Mesai Girişi**\n**Kullanıcı:** {interaction.user.mention}\n**Oyun ID:** `{gid}`\n**Giriş:** {now}"
        )


# ---------- /mesai grubu ----------
class MesaiGroup(app_commands.Group):

    def __init__(self):
        super().__init__(
            name="mesai",
            description="Mesai komutları (giris, cikis, bilgi, admin)")


MESAI = MesaiGroup()
TREE.add_command(MESAI)


# ---------- /mesai giris ----------
@MESAI.command(name="giris",
               description="Mesaiye başla (oyun ID modal ile sorulur).")
async def mesai_giris(interaction: discord.Interaction):
    if interaction.channel_id != MESAI_CHANNEL_ID:
        await interaction.response.send_message(
            f"Bu komutu sadece <#{MESAI_CHANNEL_ID}> kanalında kullanabilirsin.",
            ephemeral=True)
        return
    modal = MesaiIDModal(interaction.user.id)
    await interaction.response.send_modal(modal)


# ---------- /mesai cikis ----------
@MESAI.command(name="cikis",
               description="Aktif mesaiyi bitirir ve bugünkü toplamı yazar.")
async def mesai_cikis(interaction: discord.Interaction):
    if interaction.channel_id != MESAI_CHANNEL_ID:
        await interaction.response.send_message(
            f"Bu komutu sadece <#{MESAI_CHANNEL_ID}> kanalında kullanabilirsin.",
            ephemeral=True)
        return
    if not get_active_session(interaction.user.id):
        await interaction.response.send_message(
            "⚠️ Aktif mesain yok. Önce `/mesai giris` yap.", ephemeral=True)
        return

    end_session(interaction.user.id)
    t_today, _, _, _ = totals_for_periods(interaction.user.id)
    await interaction.response.send_message(
        f"🔴 **Mesai Çıkışı**\n**Bugün Toplam:** `{fmt_dur(t_today)}`")


# ---------- /mesai bilgi ----------
@MESAI.command(
    name="bilgi",
    description="Bugün/Hafta/Ay/Toplam + son 10 oturumunu gösterir.")
async def mesai_bilgi(interaction: discord.Interaction):
    if interaction.channel_id != MESAI_CHANNEL_ID:
        await interaction.response.send_message(
            f"Bu komutu sadece <#{MESAI_CHANNEL_ID}> kanalında kullanabilirsin.",
            ephemeral=True)
        return
    rows = get_user_sessions(interaction.user.id)
    if not rows:
        await interaction.response.send_message("🗂️ Henüz mesai kaydın yok.",
                                                ephemeral=True)
        return

    t_today, t_week, t_month, t_all = totals_for_periods(interaction.user.id)

    now = datetime.now(TR_TZ)
    lines = []
    for _, pid, st_iso, en_iso in rows[:10]:
        st = dt_from_iso(st_iso)
        en = dt_from_iso(en_iso) if en_iso else now
        dur = en - st
        lines.append(
            f"{st.strftime('%d.%m %H:%M')} → {en.strftime('%H:%M') if en_iso else '🟢 AÇIK'} | ID:{pid} | {fmt_dur(dur)}"
        )

    details = "\n".join(lines)
    text = (
        f"**{interaction.user.display_name}**\n"
        f"**Bugün:** `{fmt_dur(t_today)}` | **Hafta:** `{fmt_dur(t_week)}` | "
        f"**Ay:** `{fmt_dur(t_month)}` | **Toplam:** `{fmt_dur(t_all)}`\n\n"
        f"{details}")
    await interaction.response.send_message(text, ephemeral=True)


# ---------- /mesai admin ----------
@MESAI.command(name="admin",
               description="Admin: Kullanıcı ID ile sorgu yapar.")
@app_commands.describe(kullanici_id="Sorgulanacak Discord kullanıcı ID")
async def mesai_admin(interaction: discord.Interaction, kullanici_id: str):
    if interaction.channel_id != MESAI_CHANNEL_ID:
        await interaction.response.send_message(
            f"Bu komutu sadece <#{MESAI_CHANNEL_ID}> kanalında kullanabilirsin.",
            ephemeral=True)
        return
    if interaction.user.id not in ADMIN_IDS:
        await interaction.response.send_message("Bu komut için yetkin yok.",
                                                ephemeral=True)
        return
    if not kullanici_id.isdigit():
        await interaction.response.send_message("Kullanıcı ID sayısal olmalı.",
                                                ephemeral=True)
        return

    target_id = int(kullanici_id)
    rows = get_user_sessions(target_id)
    if not rows:
        await interaction.response.send_message("📂 Kayıt bulunamadı.",
                                                ephemeral=True)
        return

    t_today, t_week, t_month, t_all = totals_for_periods(target_id)

    now = datetime.now(TR_TZ)
    lines = []
    for _, pid, st_iso, en_iso in rows[:10]:
        st = dt_from_iso(st_iso)
        en = dt_from_iso(en_iso) if en_iso else now
        dur = en - st
        lines.append(
            f"{st.strftime('%d.%m %H:%M')} → {en.strftime('%H:%M') if en_iso else '🟢 AÇIK'} | ID:{pid} | {fmt_dur(dur)}"
        )

    details = "\n".join(lines)
    text = (
        f"👮 **Admin Sorgu:** <@{target_id}>\n"
        f"**Bugün:** `{fmt_dur(t_today)}` | **Hafta:** `{fmt_dur(t_week)}` | "
        f"**Ay:** `{fmt_dur(t_month)}` | **Toplam:** `{fmt_dur(t_all)}`\n\n"
        f"{details}")
    await interaction.response.send_message(text, ephemeral=True)


# ============== Ready & Run ==============
@CLIENT.event
async def on_ready():
    db_init()
    try:
        guild = discord.Object(id=GUILD_ID)
        TREE.copy_global_to(guild=guild)
        await TREE.sync(guild=guild)
        print(f"✅ Giriş yapıldı: {CLIENT.user} (Türkiye saati)")
    except Exception as e:
        print("⚠️ Komut senkronizasyon hatası:", e)


if __name__ == "__main__":
    keep_alive()  # önce Flask
    CLIENT.run(TOKEN)  # sonra Discord botu
