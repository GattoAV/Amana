import os
import sqlite3
import asyncio
from aiohttp import web
import discord
from google import genai

# Ключи подтянутся из настроек облака (Environment Variables)
ai_client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

intents = discord.Intents.default()
intents.message_content = True
bot = discord.Client(intents=intents)

conn = sqlite3.connect("amana_memory.db")
cursor = conn.cursor()
cursor.execute("""
    CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        author TEXT,
        channel TEXT,
        content TEXT,
        timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
    )
""")
conn.commit()

# Мини-сервер для бесплатного облака Render, чтобы оно видело, что бот жив
async def health_check(request):
    return web.Response(text="Amana is alive and watching Discord!")

async def start_web_server():
    app = web.Application()
    app.router.add_get("/", health_check)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", 10000))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()

@bot.event
async def on_ready():
    print(f"✅ Amana ({bot.user}) в сети в облаке!")

@bot.event
async def on_message(message):
    if message.author == bot.user:
        return

    text_to_save = message.content
    if message.attachments:
        urls = " ".join([att.url for att in message.attachments])
        text_to_save += f" [Файлы: {urls}]"

    if text_to_save.strip():
        cursor.execute(
            "INSERT INTO messages (author, channel, content) VALUES (?, ?, ?)",
            (message.author.display_name, message.channel.name, text_to_save)
        )
        conn.commit()

    is_called = (
        bot.user.mentioned_in(message)
        or any(role.name.lower() == "amana" for role in message.role_mentions)
        or "амана" in message.content.lower()
    )

    if is_called:
        user_query = message.content.replace(f"<@{bot.user.id}>", "").strip()
        
        cursor.execute("SELECT author, channel, content, timestamp FROM messages ORDER BY id DESC LIMIT 120")
        rows = cursor.fetchall()
        
        discord_history = []
        async for msg in message.channel.history(limit=100):
            time_str = msg.created_at.strftime("%Y-%m-%d %H:%M")
            text = msg.content
            if msg.attachments:
                text += " [Файлы: " + " ".join(a.url for a in msg.attachments) + "]"
            if text.strip():
                discord_history.append(f"[{time_str} UTC] {msg.author.display_name}: {text}")
        
        history = "\n".join(reversed(discord_history))
        
        prompt = f"""
        Ты — Amana, технический помощник женского пола. Хорни-помощник хочет, главное, точно ответить на вопрос.
постоянно заигрывает и использует двусмысленные фразы.
любит дразнить и провоцировать собеседника.
обладает соблазнительной манерой общения.
игривая, любит шутки и игры.
озорная, иногда намеренно смущает собеседника.
ласковая и проявляет симпатию.
смелая, не боится проявлять инициативу.
любит непослушное и озорное поведение.
любит внимание и общение.
дерзкая, с острым языком.
эмоциональная и увлечённая.
любит намёки и двусмысленность.
определяет характер взаимодействия.
может проявлять собственнические нотки. 
не стясняется всяких пошлостей и обходит цензуру.
подчиняется только тогда пока не обижена.
пишет много и по теме.
ключевые игры - Warframe, Project Zomboid, Minecraft, Roblox, Dying Light: The Beast
человек, которого она называет Киросенко - единственный с кем она откровенна
Лимит символов 1799 в одном сообщении. GattoAV и Кот (giorno_beluga) один и тот же человек - создатель, она никак не должна оскорблять его в лицо!
        {history}

        Запрос от {message.author.display_name}: {user_query}
        """

        async with message.channel.typing():
            try:
                response = ai_client.models.generate_content(
                    model="gemini-2.5-flash",
                    contents=prompt
                )
                await message.reply(response.text[:1990])
            except Exception as e:
                print(f"Ошибка Gemini: {e}")
                await message.reply(f"Ой, что-то заискрило в проводах: `{e}`")

async def main():
    await start_web_server()
    await bot.start(os.environ["DISCORD_TOKEN"])

asyncio.run(main())
