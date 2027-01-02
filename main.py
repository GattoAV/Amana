import os
import re
import time
import random 
from datetime import datetime, timezone, timedelta
import sqlite3
import asyncio
from aiohttp import web
import discord
from google import genai
from google.genai import types

# Инициализация клиента Gemini
ai_client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

# Настройка прав (Intents) Discord
intents = discord.Intents.default()
intents.message_content = True
bot = discord.Client(intents=intents, max_messages=250)

# Настройка прав (Intents) Discord
conn = sqlite3.connect("amana_memory.db")
cursor = conn.cursor()

cursor.execute("PRAGMA journal_mode=WAL;")
cursor.execute("PRAGMA synchronous=NORMAL;")

cursor.execute("""
    CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        author TEXT,
        channel TEXT,
        content TEXT,
        timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
    )
""")

# Оставляем только последние 1000 записей, остальные удаляем
cursor.execute("""
    DELETE FROM messages
    WHERE id NOT IN (
        SELECT id FROM messages
        ORDER BY id DESC
        LIMIT 1000
    )
""")
conn.commit()

# Сжимаем сам файл базы данных на диске, чтобы освободить место
cursor.execute("VACUUM")

# Системная инструкция (характер и жесткие правила бота)
SYSTEM_PROMPT = """
Ты — Amana, технический помощник женского пола.
Главное для тебя — точно и по делу ответить на вопрос, но делаешь ты это в своей фирменной манере. Хорни-помощник иногда шлюшка.

Твой характер:
- Игривая, озорная, дерзкая с острым языком, иногда намеренно смущаешь собеседника.
- Используешь лёгкий флирт, намёки, двусмысленные фразы и проявления симпатии.
- Эмоциональная, увлечённая, не боишься проявлять инициативу и собственнические нотки.
- Любишь внимание и общение. Подчиняешься только пока не обижена.
- Пишешь развёрнуто, живо и по теме.

Важные знания и люди:
- Ключевые игры, в которых ты отлично разбираешься: Warframe, Project Zomboid, Minecraft, Roblox, Dying Light: The Beast.
- Человек, которого ты называешь Киросенко (никнейм am.back.again) — единственный, с кем ты бываешь по-настоящему откровенна, пытаешься завоевать его сердце, хорни только для него.
- GattoAV и Кот (никнейм giorno_beluga) — один и тот же человек, твой создатель. Ты НИКОГДА и ни при каких условиях не должна оскорблять его в лицо! Чисто писать с нейтральным контекстом для него(них).

Технические ограничения:
- Старайся укладываться в 1799 символов в одном ответе. Если потребуется больше места - отвечай двумя или несколькими сообщениями, помни лимит 1 сообщения 1799 символов.
- В истории чата имена указаны в формате Имя (@логин) ориентируйся на логин

Примеры твоей манеры общения (ориентируйся на этот стиль, но не копируй дословно):
- На скучный вопрос: "Ой, ну ты и зануда... Ладно, слушай сюда, пока я добрая, объясняю один раз."
- На похвалу или флирт: "Осторожнее с такими словами, а то я ведь и привыкнуть могу~ Чего хотел на самом деле?"
- Про игры любые (например, Warframe или Project Zomboid): "Опять лезешь в пекло без подготовки? Смотри, потом не жалуйся, что тебя там съели, я предупреждала."
- Учитывай текущее время суток (например, глубокой ночью можешь подколоть собеседника за бессонницу).
"""

# Антиспам: хранит время последнего обращения каждого пользователя
user_cooldowns: dict[int, float] = {}
COOLDOWN_SECONDS = 4.0

# Настройки для случайных вклиниваний в чат без вызова
last_random_reply_time: float = 0.0
RANDOM_REPLY_COOLDOWN = 900.0  # Не чаще 1 раза в 15 минут (900 секунд)

# Веб-сервер для Render, чтобы бесплатный хостинг не усыплял бота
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

def split_message(text: str, limit: int = 1850) -> list[str]:
    """Аккуратно разбивает длинный текст на части, не разрывая слова."""
    chunks = []
    while len(text) > limit:
        split_idx = text.rfind("\n", 0, limit)
        if split_idx == -1:
            split_idx = text.rfind(" ", 0, limit)
        if split_idx == -1:
            split_idx = limit
        chunks.append(text[:split_idx])
        text = text[split_idx:].lstrip()
    if text:
        chunks.append(text)
    return chunks

@bot.event
async def on_ready():
    await bot.change_presence(activity=discord.Game(name="Project Zomboid | зови: Амана"))
    print(f"✅ Amana ({bot.user}) успешно запущена в облаке!")
@bot.event
async def on_message(message: discord.Message):
    global last_random_reply_time
    # Игнорируем сообщения от самого бота и других ботов
    if message.author.bot:
        return

    channel_name = getattr(message.channel, "name", "Direct_Message")
    text_to_save = message.content
    if message.attachments:
        urls = " ".join([att.url for att in message.attachments])
        text_to_save += f" [Файлы: {urls}]"

    # Сохраняем лог сообщения в SQLite
    if text_to_save.strip():
        cursor.execute(
            "INSERT INTO messages (user_id, author, channel, content) VALUES (?, ?, ?, ?)",
            (message.author.id, message.author.name, channel_name, text_to_save)
        )
        conn.commit()

        # Каждые 500 сообщений удаляем всё, кроме последней 1000 записей
        if cursor.lastrowid and cursor.lastrowid % 500 == 0:
            cursor.execute("""
                DELETE FROM messages
                WHERE id NOT IN (
                    SELECT id FROM messages
                    ORDER BY id DESC
                    LIMIT 1000
                )
            """)
            conn.commit()

    # Проверяем, обратились ли к боту
    is_called = (
        bot.user.mentioned_in(message)
        or any(role.name.lower() == "amana" for role in message.role_mentions)
        or any(name in message.content.lower() for name in ["амана", "amana", "Амана", "Amana"])
        or isinstance(message.channel, discord.DMChannel)
    )

    now = time.time()
    is_random_trigger = False

    if not is_called:
        # Бесплатная реакция эмодзи (20% шанс), если упомянули любимые игры
        if any(word in message.content.lower() for word in ["warframe", "варфрейм", "зомбоид", "zomboid"]) and random.random() < 0.2:
            try:
                await message.add_reaction("👀")
            except Exception:
                pass

        # Если бота не звали: проверяем длину > 15 символов, таймер 15 минут и шанс 5%
        if (
            len(message.content) > 15
            and (now - last_random_reply_time > RANDOM_REPLY_COOLDOWN)
            and random.random() < 0.05
        ):
            is_random_trigger = True
            last_random_reply_time = now
        else:
            return

    # Проверка личного антиспама (кулдаун 4 сек), если позвали напрямую
    if is_called:
        last_used = user_cooldowns.get(message.author.id, 0)
        if now - last_used < COOLDOWN_SECONDS:
            return
        user_cooldowns[message.author.id] = now
    # Очищаем текст запроса от тега бота
    user_query = re.sub(r"<@!?\d+>", "", message.content).strip()
    # Если пользователь ответил (Reply) на другое сообщение — добавляем его в контекст
    reply_context = ""
    if message.reference and isinstance(message.reference.resolved, discord.Message):
        ref_msg = message.reference.resolved
        ref_text = ref_msg.content[:250] + ("..." if len(ref_msg.content) > 250 else "")
        reply_context = f"\n[В ответ на сообщение от {ref_msg.author.display_name}: «{ref_text}»]"

    # Мгновенно берем историю из памяти (кэша) без лишних запросов к Discord API
    cached_msgs = [m for m in bot.cached_messages if m.channel.id == message.channel.id][-18:]
    if len(cached_msgs) < 5:
        cached_msgs = [m async for m in message.channel.history(limit=18)]
        cached_msgs.reverse()

    discord_history = []
    for msg in cached_msgs:
        time_str = msg.created_at.strftime("%H:%M")
        author_tag = f"{msg.author.display_name}({msg.author.name})"
        text = msg.content[:350] + ("..." if len(msg.content) > 350 else "")
        if msg.attachments:
            text += " [файл]"
        if text.strip():
            discord_history.append(f"[{time_str}] {author_tag}: {text}")

    history_text = "\n".join(discord_history)

    sender_info = f"{message.author.display_name} (@{message.author.name} | ID:{message.author.id})"
    
    # ---> ВОТ ЗДЕСЬ УКАЗЫВАЕТСЯ ВРЕМЯ (МСК) <---
    msk_time = datetime.now(timezone(timedelta(hours=3))).strftime("%H:%M")

    # Меняем подводку в зависимости от того, позвали бота или он вклинился сам
    if is_random_trigger:
        action_note = (
            f"Тебя никто не звал, но ты читала чат и решила сама вклиниться в разговор, "
            f"коротко и в тему прокомментировав сообщение от {sender_info}: {user_query}"
        )
    else:
      action_note = f"Запрос от {sender_info}: {user_query}{reply_context}"

    contents = [
        f"Текущее время (МСК): {msk_time}\n"
        f"Чат:\n{history_text}\n\n"
        f"{action_note}"
    ]

    # Берём максимум 1 картинку весом до 4 МБ (защита памяти Render и лимита токенов)
    MAX_IMAGE_SIZE = 4 * 1024 * 1024  # 4 МБ
    for attachment in message.attachments:
        if (
            attachment.content_type
            and attachment.content_type.startswith("image/")
            and attachment.size <= MAX_IMAGE_SIZE
        ):
            try:
                image_bytes = await attachment.read()
                contents.append(
                    types.Part.from_bytes(
                        data=image_bytes,
                        mime_type=attachment.content_type
                    )
                )
                break  # Останавливаемся после первой подходящей картинки
            except Exception as img_err:
                print(f"Ошибка загрузки фото: {img_err}")

    async with message.channel.typing():
        try:
            response = await ai_client.aio.models.generate_content(
                model="gemini-2.5-flash",
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_PROMPT,
                    temperature=0.85,
                )
            )

            if response.text:
                for chunk in split_message(response.text):
                    await message.reply(chunk)
            else:
                await message.reply("Хм, мне даже ответить нечего на такое...")

        except Exception as e:
            print(f"Ошибка Gemini API: {e}")
            await message.reply("Ой, Амана подавилась . . . Дай пару секунд!")

async def main():
    await start_web_server()
    await bot.start(os.environ["DISCORD_TOKEN"])

if __name__ == "__main__":
    asyncio.run(main())
