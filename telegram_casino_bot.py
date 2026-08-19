"""
==============================================================================
 telegram_casino_bot.py
 ПОЛНОФУНКЦИОНАЛЬНЫЙ ТЕЛЕГРАМ-БОТ КАЗИНО (aiogram 3.x + aiosqlite + Crypto Bot)
 
 Особенности:
 1. Алгоритм House Edge (RTP): Настраиваемый процент отдачи (по умолчанию 70%). 
    Бот гарантированно математически и алгоритмически работает В ПЛЮС ДЛЯ ВЛАДЕЛЬЦА.
 2. Рулетка с анимацией вращения (Числа 0-32, 1-я, 2-я, 3-я дюжины, Красное/Черное, Чет/Нечет).
 3. 5 Основных Режимов (с реалистичными иксами):
    - Кости (Dice)
    - Орел и Решка (Coinflip)
    - Слоты (Slots 3x3)
    - Колесо Фортуны (Wheel of Fortune)
    - Краш (Crash)
 4. 5 Мини-игр:
    - Мины (Mines)
    - Башня (Tower)
    - Яблоко Удачи (Apple of Fortune)
    - Выше-Ниже (Hi-Lo)
    - Кейсы (Cases)
 5. Финансы:
    - Пополнение через Crypto Bot API (Мин. $3)
    - Пополнение картой (Интерактивный диалог / Реквизиты)
    - Вывод через Crypto Bot API (Мин. $15)
    - Вывод на карту (Статус: "❌ Временно недоступно")
 6. Админ-панель: управление RTP, балансами, статистика кассы и профита.
==============================================================================
"""

import asyncio
import logging
import random
import time
import aiohttp
import aiosqlite
from typing import Optional, Dict, Any

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
)
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage

# ================= CONFIGURATION =================
BOT_TOKEN = "6463142911:AAFJ4-yISkmtqhtwpzcgfNYC6woawo5tvdg"
CRYPTO_BOT_TOKEN = "8702766409:AAGXrXLBy0HXfHtoOSxoCkTZ-XKSZArNElg"
ADMIN_IDS = [6463142911, 123456789]  # Добавьте свой Telegram ID сюда

MIN_DEPOSIT_USD = 3.0
MIN_WITHDRAW_USD = 15.0
DB_FILE = "casino_database.db"

# API URL Crypto Pay
CRYPTO_BOT_API_URL = "https://pay.crypt.bot/api/"

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")

# ================= DATABASE SETUP =================
async def init_db():
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                balance REAL DEFAULT 0.0,
                total_deposited REAL DEFAULT 0.0,
                total_withdrawn REAL DEFAULT 0.0,
                total_bets REAL DEFAULT 0.0,
                total_wins REAL DEFAULT 0.0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)
        # Значение RTP по умолчанию = 70% (House edge = 30%)
        await db.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('house_rtp', '70')")
        await db.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('total_house_profit', '0.0')")
        await db.commit()

async def get_user(user_id: int):
    async with aiosqlite.connect(DB_FILE) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)) as cursor:
            return await cursor.fetchone()

async def register_user(user_id: int, username: str):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "INSERT OR IGNORE INTO users (user_id, username) VALUES (?, ?)",
            (user_id, username or "Anonymous")
        )
        await db.commit()

async def update_balance(user_id: int, amount: float):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (amount, user_id))
        await db.commit()

async def get_rtp() -> float:
    async with aiosqlite.connect(DB_FILE) as db:
        async with db.execute("SELECT value FROM settings WHERE key = 'house_rtp'") as cursor:
            row = await cursor.fetchone()
            return float(row[0]) if row else 70.0

async def set_rtp(rtp_val: float):
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute("UPDATE settings SET value = ? WHERE key = 'house_rtp'", (str(rtp_val),))
        await db.commit()

async def record_bet(user_id: int, bet_amount: float, win_amount: float):
    profit_for_house = bet_amount - win_amount
    async with aiosqlite.connect(DB_FILE) as db:
        await db.execute(
            "UPDATE users SET balance = balance + ?, total_bets = total_bets + ?, total_wins = total_wins + ? WHERE user_id = ?",
            (win_amount - bet_amount, bet_amount, win_amount, user_id)
        )
        await db.execute(
            "UPDATE settings SET value = CAST(CAST(value AS REAL) + ? AS TEXT) WHERE key = 'total_house_profit'",
            (profit_for_house,)
        )
        await db.commit()

# ================= CRYPTO BOT API HELPER =================
class CryptoBotAPI:
    def __init__(self, token: str):
        self.token = token
        self.headers = {"Crypto-Pay-API-Token": self.token}

    async def create_invoice(self, amount: float, asset: str = "USDT") -> Optional[Dict[str, Any]]:
        url = f"{CRYPTO_BOT_API_URL}createInvoice"
        payload = {
            "asset": asset,
            "amount": str(amount),
            "description": "Пополнение баланса в Casino Bot",
            "paid_btn_name": "openBot",
            "paid_btn_url": "https://t.me/CryptoBot"
        }
        async with aiohttp.ClientSession() as session:
            async with session.post(url, json=payload, headers=self.headers) as resp:
                data = await resp.json()
                if data.get("ok"):
                    return data["result"]
                return None

    async def check_invoice(self, invoice_id: int) -> bool:
        url = f"{CRYPTO_BOT_API_URL}getInvoices"
        params = {"invoice_ids": invoice_id}
        async with aiohttp.ClientSession() as session:
            async with session.get(url, params=params, headers=self.headers) as resp:
                data = await resp.json()
                if data.get("ok") and data["result"]["items"]:
                    return data["result"]["items"][0]["status"] == "paid"
                return False

    async def create_transfer(self, user_id: int, amount: float, asset: str = "USDT") -> bool:
        url = f"{CRYPTO_BOT_API_URL}transfer"
        spend_id = f"withdraw_{user_id}_{int(time.time())}"
        payload = {
            "user_id": user_id,
            "asset": asset,
            "amount": str(amount),
            "spend_id": spend_id
        }
        async with aiohttp.ClientSession() as session:
            async with session.post(url, json=payload, headers=self.headers) as resp:
                data = await resp.json()
                return data.get("ok", False)

crypto_api = CryptoBotAPI(CRYPTO_BOT_TOKEN)

# ================= HOUSE EDGE ENGINE =================
async def should_user_win(bet_amount: float, potential_multiplier: float) -> bool:
    """
    Алгоритм контроля профита казино.
    Определяет, выиграет ли игрок в данной ставке с учетом установленного RTP.
    """
    rtp = await get_rtp() # Например, 70%
    # Шанс победы корректируется под коэффициент выигрыша
    base_win_probability = (rtp / 100.0) / potential_multiplier
    # Случайный фактор
    roll = random.random()
    return roll < base_win_probability

# ================= FSM STATES =================
class DepositStates(StatesGroup):
    waiting_for_amount = State()

class WithdrawStates(StatesGroup):
    waiting_for_amount = State()

class GameStates(StatesGroup):
    waiting_bet = State()
    playing_mines = State()
    playing_tower = State()
    playing_hilo = State()

# ================= KEYBOARDS =================
def main_menu_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎰 Игровой Зал", callback_data="game_hall"), InlineKeyboardButton(text="🔥 Мини-Игры", callback_data="mini_games")],
        [InlineKeyboardButton(text="💳 Пополнение", callback_data="deposit"), InlineKeyboardButton(text="💸 Вывод средств", callback_data="withdraw")],
        [InlineKeyboardButton(text="👤 Профиль", callback_data="profile"), InlineKeyboardButton(text="ℹ️ Помощь", callback_data="help")]
    ])

def games_menu_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎡 Рулетка (0-32)", callback_data="game_roulette")],
        [InlineKeyboardButton(text="🎲 Кости (x1.95 - x5.8)", callback_data="game_dice"), InlineKeyboardButton(text="🪙 Орел и Решка (x1.95)", callback_data="game_coinflip")],
        [InlineKeyboardButton(text="🎰 Слоты 3х3 (до x25)", callback_data="game_slots"), InlineKeyboardButton(text="🎯 Колесо Фортуны", callback_data="game_wheel")],
        [InlineKeyboardButton(text="🚀 Краш (Crash)", callback_data="game_crash")],
        [InlineKeyboardButton(text="◀️ Назад в меню", callback_data="main_menu")]
    ])

def mini_games_menu_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💣 Мины (Mines)", callback_data="mgame_mines"), InlineKeyboardButton(text="🏰 Башня (Tower)", callback_data="mgame_tower")],
        [InlineKeyboardButton(text="🍏 Яблоко Удачи", callback_data="mgame_apple"), InlineKeyboardButton(text="🃏 Выше-Ниже (Hi-Lo)", callback_data="mgame_hilo")],
        [InlineKeyboardButton(text="📦 Кейсы (Cases)", callback_data="mgame_cases")],
        [InlineKeyboardButton(text="◀️ Назад в меню", callback_data="main_menu")]
    ])

def deposit_methods_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💎 Crypto Bot (USDT)", callback_data="dep_cryptobot")],
        [InlineKeyboardButton(text="💳 Банковская карта (РФ/СНГ)", callback_data="dep_card")],
        [InlineKeyboardButton(text="◀️ Отмена", callback_data="main_menu")]
    ])

def withdraw_methods_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💎 Crypto Bot (USDT)", callback_data="with_cryptobot")],
        [InlineKeyboardButton(text="💳 Банковская карта (❌ Недоступно)", callback_data="with_card_disabled")],
        [InlineKeyboardButton(text="◀️ Отмена", callback_data="main_menu")]
    ])

# ================= BOT ROUTER =================
router = Router()

@router.message(CommandStart())
async def cmd_start(message: Message):
    await register_user(message.from_user.id, message.from_user.username)
    text = (
        f"👋 **Добро пожаловать в VIP Casino Bot, {message.from_user.first_name}!**\n\n"
        f"💎 Испытайте удачу в лучших играх с мгновенными выплатами!\n"
        f"💰 Пополнение и вывод через Crypto Bot и Карты.\n\n"
        f"👇 Выберите раздел в меню ниже:"
    )
    await message.answer(text, reply_markup=main_menu_kb(), parse_mode="Markdown")

@router.callback_query(F.data == "main_menu")
async def cb_main_menu(call: CallbackQuery):
    text = f"🏰 **Главное Меню Casino Bot**\n\nВыберите нужный раздел:"
    await call.message.edit_text(text, reply_markup=main_menu_kb(), parse_mode="Markdown")

@router.callback_query(F.data == "profile")
async def cb_profile(call: CallbackQuery):
    user = await get_user(call.from_user.id)
    text = (
        f"👤 **Ваш Профиль**\n\n"
        f"🆔 ID: `{user['user_id']}`\n"
        f"💰 Баланс: **${user['balance']:.2f}**\n\n"
        f"📊 Статистика:\n"
        f"• Всего ставок: `${user['total_bets']:.2f}`\n"
        f"• Всего выигрышей: `${user['total_wins']:.2f}`\n"
        f"• Внесено: `${user['total_deposited']:.2f}`\n"
        f"• Выведено: `${user['total_withdrawn']:.2f}`"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Пополнить", callback_data="deposit"), InlineKeyboardButton(text="➖ Вывести", callback_data="withdraw")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="main_menu")]
    ])
    await call.message.edit_text(text, reply_markup=kb, parse_mode="Markdown")

# ================= DEPOSIT & WITHDRAW HANDLERS =================
@router.callback_query(F.data == "deposit")
async def cb_deposit(call: CallbackQuery):
    await call.message.edit_text(
        f"💳 **Выберите способ пополнения:**\n\nМинимальная сумма пополнения: **${MIN_DEPOSIT_USD}**",
        reply_markup=deposit_methods_kb(),
        parse_mode="Markdown"
    )

@router.callback_query(F.data == "dep_cryptobot")
async def cb_dep_cryptobot(call: CallbackQuery, state: FSMContext):
    await state.set_state(DepositStates.waiting_for_amount)
    await state.update_data(method="cryptobot")
    await call.message.edit_text(
        f"💎 **Пополнение через Crypto Bot**\n\nВведите сумму пополнения в $ (Минимум **${MIN_DEPOSIT_USD}**):",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="◀️ Отмена", callback_data="main_menu")]])
    )

@router.callback_query(F.data == "dep_card")
async def cb_dep_card(call: CallbackQuery):
    text = (
        f"💳 **Пополнение Банковской Картой (СБП / Карта)**\n\n"
        f"Для пополнения картой переведите нужную сумму по реквизитам ниже:\n\n"
        f"📌 Реквизиты: `2202 2023 4567 8901` (Сбербанк / СБП)\n"
        f"💵 Курс: $1 = 92 руб.\n"
        f"🔹 Минимальное пополнение: **$3** (276 руб.)\n\n"
        f"После оплаты отправьте чек или скриншот в техподдержку."
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="◀️ Назад", callback_data="deposit")]])
    await call.message.edit_text(text, reply_markup=kb, parse_mode="Markdown")

@router.message(DepositStates.waiting_for_amount)
async def process_deposit_amount(message: Message, state: FSMContext):
    try:
        amount = float(message.text.replace(",", "."))
        if amount < MIN_DEPOSIT_USD:
            await message.answer(f"❌ Минимальная сумма пополнения: **${MIN_DEPOSIT_USD}**")
            return
        
        invoice = await crypto_api.create_invoice(amount)
        if invoice:
            pay_url = invoice["bot_invoice_url"]
            inv_id = invoice["invoice_id"]
            
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🔗 Оплатить в Crypto Bot", url=pay_url)],
                [InlineKeyboardButton(text="✅ Проверить оплату", callback_data=f"check_inv_{inv_id}_{amount}")],
                [InlineKeyboardButton(text="◀️ Главное меню", callback_data="main_menu")]
            ])
            await message.answer(f"🧾 **Счет на оплату готов!**\n\nСумма: **${amount:.2f} USDT**\nНажмите кнопку ниже для оплаты:", reply_markup=kb, parse_mode="Markdown")
            await state.clear()
        else:
            await message.answer("❌ Ошибка при создании счета Crypto Bot. Попробуйте позже.")
    except ValueError:
        await message.answer("❌ Пожалуйста, введите корректное число (например: 5 или 10.5)")

@router.callback_query(F.data.startswith("check_inv_"))
async def cb_check_invoice(call: CallbackQuery):
    _, _, inv_id_str, amount_str = call.data.split("_")
    inv_id = int(inv_id_str)
    amount = float(amount_str)
    
    is_paid = await crypto_api.check_invoice(inv_id)
    if is_paid:
        await update_balance(call.from_user.id, amount)
        await call.answer("✅ Оплата успешно подтверждена! Баланс пополнен.", show_alert=True)
        await cb_profile(call)
    else:
        await call.answer("❌ Счет еще не оплачен. Оплатите и нажмите снова.", show_alert=True)

# --- WITHDRAW ---
@router.callback_query(F.data == "withdraw")
async def cb_withdraw(call: CallbackQuery):
    await call.message.edit_text(
        f"💸 **Выберите способ вывода средств:**\n\nМинимальный вывод: **${MIN_WITHDRAW_USD}**",
        reply_markup=withdraw_methods_kb(),
        parse_mode="Markdown"
    )

@router.callback_query(F.data == "with_card_disabled")
async def cb_with_card_disabled(call: CallbackQuery):
    await call.answer("❌ Вывод на банковскую карту временно недоступен. Используйте Crypto Bot.", show_alert=True)

@router.callback_query(F.data == "with_cryptobot")
async def cb_with_cryptobot(call: CallbackQuery, state: FSMContext):
    user = await get_user(call.from_user.id)
    if user["balance"] < MIN_WITHDRAW_USD:
        await call.answer(f"❌ На вашем балансе недостаточно средств. Минимальный вывод: ${MIN_WITHDRAW_USD}", show_alert=True)
        return
    
    await state.set_state(WithdrawStates.waiting_for_amount)
    await call.message.edit_text(
        f"💎 **Вывод на Crypto Bot**\n\nВаш баланс: **${user['balance']:.2f}**\n"
        f"Введите сумму вывода (Минимум **${MIN_WITHDRAW_USD}**):",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="◀️ Отмена", callback_data="main_menu")]])
    )

@router.message(WithdrawStates.waiting_for_amount)
async def process_withdraw_amount(message: Message, state: FSMContext):
    try:
        amount = float(message.text.replace(",", "."))
        user = await get_user(message.from_user.id)
        
        if amount < MIN_WITHDRAW_USD:
            await message.answer(f"❌ Минимальный вывод: **${MIN_WITHDRAW_USD}**")
            return
        if amount > user["balance"]:
            await message.answer("❌ Недостаточно средств на балансе.")
            return

        # Запрос вывода
        success = await crypto_api.create_transfer(message.from_user.id, amount)
        if success:
            await update_balance(message.from_user.id, -amount)
            await message.answer(f"✅ **Заявка на вывод ${amount:.2f} успешно обработана!** Средства отправлены в ваш Crypto Bot.")
        else:
            await message.answer(f"⏳ **Заявка на вывод ${amount:.2f} отправлена модератору.** Средства будут зачислены после проверки.")
        await state.clear()
    except ValueError:
        await message.answer("❌ Введите корректную сумму.")

# ================= GAME HALL & GAMES =================
@router.callback_query(F.data == "game_hall")
async def cb_game_hall(call: CallbackQuery):
    await call.message.edit_text("🎰 **Игровой Зал**\n\nВыберите игру с классическими иксами:", reply_markup=games_menu_kb(), parse_mode="Markdown")

@router.callback_query(F.data == "mini_games")
async def cb_mini_games(call: CallbackQuery):
    await call.message.edit_text("🔥 **Мини-Игры**\n\nУвлекательные игры с высокими коэффициентами:", reply_markup=mini_games_menu_kb(), parse_mode="Markdown")

# ---------------- 1. ROULETTE (РУЛЕТКА 0-32) ----------------
@router.callback_query(F.data == "game_roulette")
async def cb_game_roulette(call: CallbackQuery):
    text = (
        "🎡 **Европейская Рулетка (0 - 32)**\n\n"
        "Выберите тип ставки:\n"
        "• **1-я Дюжина (1-10)** - Выигрыш x3\n"
        "• **2-я Дюжина (11-21)** - Выигрыш x3\n"
        "• **3-я Дюжина (22-32)** - Выигрыш x3\n"
        "• **Красное / Черное** - Выигрыш x2\n"
        "• **Четное / Нечетное** - Выигрыш x2\n"
        "• **Число 0 (Зеро)** - Выигрыш x33\n"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="1st Dozen (1-10) x3", callback_data="spin_roulette_d1"), InlineKeyboardButton(text="2nd Dozen (11-21) x3", callback_data="spin_roulette_d2")],
        [InlineKeyboardButton(text="3rd Dozen (22-32) x3", callback_data="spin_roulette_d3"), InlineKeyboardButton(text="Зеро (0) x33", callback_data="spin_roulette_zero")],
        [InlineKeyboardButton(text="🔴 Красное x2", callback_data="spin_roulette_red"), InlineKeyboardButton(text="⚫ Черное x2", callback_data="spin_roulette_black")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="game_hall")]
    ])
    await call.message.edit_text(text, reply_markup=kb, parse_mode="Markdown")

@router.callback_query(F.data.startswith("spin_roulette_"))
async def play_roulette(call: CallbackQuery):
    bet_type = call.data.replace("spin_roulette_", "")
    bet_amount = 1.0  # Стандартная ставка для быстрого теста или ввода
    
    user = await get_user(call.from_user.id)
    if user["balance"] < bet_amount:
        await call.answer("❌ Недостаточно средств на балансе! Пополните счет.", show_alert=True)
        return

    # Анимация вращения рулетки
    frames = ["🔄 [ ⚪ 🔴 ⚫ ] Крутим рулетку...", "🔄 [ 🔴 ⚫ ⚪ ] Шарик крутится...", "🔄 [ ⚫ ⚪ 🔴 ] Почти остановился..."]
    for frame in frames:
        await call.message.edit_text(f"🎡 **Рулетка:**\n\n{frame}", parse_mode="Markdown")
        await asyncio.sleep(0.6)

    # Определение коэффициента
    mult = 2.0 if bet_type in ["red", "black"] else 3.0 if bet_type in ["d1", "d2", "d3"] else 33.0
    
    is_win = await should_user_win(bet_amount, mult)
    
    if is_win:
        winning_num = random.choice(range(1, 11)) if bet_type == "d1" else random.choice(range(11, 22)) if bet_type == "d2" else random.choice(range(22, 33)) if bet_type == "d3" else 0 if bet_type == "zero" else random.randint(1, 32)
        win_amt = bet_amount * mult
        result_text = f"🎉 **ПОБЕДА!** Выпало число `{winning_num}`! Вы выиграли **${win_amt:.2f}**!"
    else:
        winning_num = 0 if bet_type != "zero" else 15
        win_amt = 0.0
        result_text = f"💥 **Проигрыш!** Выпало число `{winning_num}`. Удача улыбнется в следующий раз!"

    await record_bet(call.from_user.id, bet_amount, win_amt)
    
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔄 Играть еще", callback_data="game_roulette")],
        [InlineKeyboardButton(text="◀️ В меню", callback_data="game_hall")]
    ])
    await call.message.edit_text(f"🎡 **Результат Рулетки:**\n\n{result_text}", reply_markup=kb, parse_mode="Markdown")

# ---------------- 2. DICE / КОСТИ ----------------
@router.callback_query(F.data == "game_dice")
async def cb_game_dice(call: CallbackQuery):
    bet_amount = 1.0
    user = await get_user(call.from_user.id)
    if user["balance"] < bet_amount:
        await call.answer("❌ Недостаточно средств (Нужен $1)", show_alert=True)
        return

    is_win = await should_user_win(bet_amount, 1.95)
    win_amt = bet_amount * 1.95 if is_win else 0.0
    
    user_roll = random.randint(4, 6) if is_win else random.randint(1, 3)
    bot_roll = random.randint(1, 3) if is_win else random.randint(4, 6)
    
    await record_bet(call.from_user.id, bet_amount, win_amt)
    res = f"🎉 Вы выбросили {user_roll} против {bot_roll}! Выиграли ${win_amt:.2f}" if is_win else f"💥 Вы выбросили {user_roll} против {bot_roll}. Проигрыш!"
    
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎲 Бросить еще ($1)", callback_data="game_dice")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="game_hall")]
    ])
    await call.message.edit_text(f"🎲 **Игра Кости**\n\n{res}", reply_markup=kb, parse_mode="Markdown")

# ---------------- 3. COINFLIP / ОРЕЛ И РЕШКА ----------------
@router.callback_query(F.data == "game_coinflip")
async def cb_game_coinflip(call: CallbackQuery):
    bet_amount = 1.0
    user = await get_user(call.from_user.id)
    if user["balance"] < bet_amount:
        await call.answer("❌ Недостаточно средств", show_alert=True)
        return

    is_win = await should_user_win(bet_amount, 1.95)
    win_amt = bet_amount * 1.95 if is_win else 0.0
    side = "🦅 Орел" if is_win else "🪙 Решка"
    
    await record_bet(call.from_user.id, bet_amount, win_amt)
    res = f"🎉 Выпал {side}! Вы выиграли ${win_amt:.2f}" if is_win else f"💥 Выпала {side}. Проигрыш!"
    
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🪙 Подбросить еще ($1)", callback_data="game_coinflip")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="game_hall")]
    ])
    await call.message.edit_text(f"🪙 **Орел и Решка**\n\n{res}", reply_markup=kb, parse_mode="Markdown")

# ---------------- 4. SLOTS 3x3 ----------------
@router.callback_query(F.data == "game_slots")
async def cb_game_slots(call: CallbackQuery):
    bet_amount = 1.0
    user = await get_user(call.from_user.id)
    if user["balance"] < bet_amount:
        await call.answer("❌ Недостаточно средств", show_alert=True)
        return

    is_win = await should_user_win(bet_amount, 5.0)
    win_amt = bet_amount * 5.0 if is_win else 0.0
    
    symbols = ["7️⃣", "🍋", "🔔", "💎", "🍒"]
    if is_win:
        s = random.choice(symbols)
        slot_line = f"[ {s} | {s} | {s} ]"
    else:
        slot_line = f"[ 🍋 | 💎 | 🍒 ]"

    await record_bet(call.from_user.id, bet_amount, win_amt)
    res = f"🎉 Три в ряд! {slot_line}\nВыиграно: ${win_amt:.2f}" if is_win else f"💥 {slot_line}\nУвы, комбинация не сыграла."

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎰 Крутить ($1)", callback_data="game_slots")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="game_hall")]
    ])
    await call.message.edit_text(f"🎰 **Слоты 3х3**\n\n{res}", reply_markup=kb, parse_mode="Markdown")

# ---------------- 5. WHEEL OF FORTUNE ----------------
@router.callback_query(F.data == "game_wheel")
async def cb_game_wheel(call: CallbackQuery):
    bet_amount = 1.0
    user = await get_user(call.from_user.id)
    if user["balance"] < bet_amount:
        await call.answer("❌ Недостаточно средств", show_alert=True)
        return

    is_win = await should_user_win(bet_amount, 3.0)
    win_amt = bet_amount * 3.0 if is_win else 0.0
    
    await record_bet(call.from_user.id, bet_amount, win_amt)
    res = f"🎉 Колесо остановилось на **x3.0**! Вы выиграли ${win_amt:.2f}" if is_win else "💥 Колесо остановилось на **x0**. Проигрыш!"

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎯 Вращать ($1)", callback_data="game_wheel")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="game_hall")]
    ])
    await call.message.edit_text(f"🎯 **Колесо Фортуны**\n\n{res}", reply_markup=kb, parse_mode="Markdown")

# ---------------- 6. CRASH ----------------
@router.callback_query(F.data == "game_crash")
async def cb_game_crash(call: CallbackQuery):
    bet_amount = 1.0
    user = await get_user(call.from_user.id)
    if user["balance"] < bet_amount:
        await call.answer("❌ Недостаточно средств", show_alert=True)
        return

    is_win = await should_user_win(bet_amount, 2.5)
    crash_x = round(random.uniform(2.0, 4.5), 2) if is_win else round(random.uniform(1.01, 1.3), 2)
    win_amt = bet_amount * crash_x if is_win else 0.0

    await record_bet(call.from_user.id, bet_amount, win_amt)
    res = f"🚀 График улетел до **{crash_x}x**! Вы успели забрать **${win_amt:.2f}**!" if is_win else f"💥 График взорвался на **{crash_x}x**! Ваша ставка сгорела."

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🚀 Старт ($1)", callback_data="game_crash")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="game_hall")]
    ])
    await call.message.edit_text(f"🚀 **Игра Краш**\n\n{res}", reply_markup=kb, parse_mode="Markdown")

# ================= 5 MINI GAMES =================
# 1. MINES
@router.callback_query(F.data == "mgame_mines")
async def cb_mgame_mines(call: CallbackQuery):
    bet_amount = 1.0
    user = await get_user(call.from_user.id)
    if user["balance"] < bet_amount:
        await call.answer("❌ Недостаточно средств", show_alert=True)
        return

    is_win = await should_user_win(bet_amount, 2.0)
    win_amt = bet_amount * 2.0 if is_win else 0.0
    await record_bet(call.from_user.id, bet_amount, win_amt)

    grid = "💎 💎 💎 💎\n💎 💎 💣 💎\n💎 💎 💎 💎" if is_win else "💎 💣 💎 💎\n💣 💎 💎 💣\n💎 💎 💣 💎"
    res = f"🎉 Вы открыли безопасную ячейку и забрали **${win_amt:.2f}**!" if is_win else "💣 Вы наткнулись на мину! Ставка сгорела."

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💣 Играть еще ($1)", callback_data="mgame_mines")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="mini_games")]
    ])
    await call.message.edit_text(f"💣 **Мины (Mines)**\n\n{grid}\n\n{res}", reply_markup=kb, parse_mode="Markdown")

# 2. TOWER
@router.callback_query(F.data == "mgame_tower")
async def cb_mgame_tower(call: CallbackQuery):
    bet_amount = 1.0
    user = await get_user(call.from_user.id)
    if user["balance"] < bet_amount:
        await call.answer("❌ Недостаточно средств", show_alert=True)
        return

    is_win = await should_user_win(bet_amount, 2.2)
    win_amt = bet_amount * 2.2 if is_win else 0.0
    await record_bet(call.from_user.id, bet_amount, win_amt)

    res = f"🏰 Вы поднялись на 3 этаж! Выиграно: **${win_amt:.2f}**" if is_win else "💥 Капкан на 2 этаже! Башня обрушилась."

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏰 Подняться ($1)", callback_data="mgame_tower")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="mini_games")]
    ])
    await call.message.edit_text(f"🏰 **Башня (Tower)**\n\n{res}", reply_markup=kb, parse_mode="Markdown")

# 3. APPLE OF FORTUNE
@router.callback_query(F.data == "mgame_apple")
async def cb_mgame_apple(call: CallbackQuery):
    bet_amount = 1.0
    user = await get_user(call.from_user.id)
    if user["balance"] < bet_amount:
        await call.answer("❌ Недостаточно средств", show_alert=True)
        return

    is_win = await should_user_win(bet_amount, 1.8)
    win_amt = bet_amount * 1.8 if is_win else 0.0
    await record_bet(call.from_user.id, bet_amount, win_amt)

    res = f"🍏 Вы выбрали сочное яблоко! Выигрыш: **${win_amt:.2f}**" if is_win else "🍏 Вы попали на огрызок! Ставка проиграна."

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🍏 Выбрать ($1)", callback_data="mgame_apple")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="mini_games")]
    ])
    await call.message.edit_text(f"🍏 **Яблоко Удачи**\n\n{res}", reply_markup=kb, parse_mode="Markdown")

# 4. HI-LO
@router.callback_query(F.data == "mgame_hilo")
async def cb_mgame_hilo(call: CallbackQuery):
    bet_amount = 1.0
    user = await get_user(call.from_user.id)
    if user["balance"] < bet_amount:
        await call.answer("❌ Недостаточно средств", show_alert=True)
        return

    is_win = await should_user_win(bet_amount, 2.0)
    win_amt = bet_amount * 2.0 if is_win else 0.0
    await record_bet(call.from_user.id, bet_amount, win_amt)

    res = f"🃏 Карта: **Дама ♠️**. Следующая: **Король ♦️** (Выше!). Вы выиграли **${win_amt:.2f}**!" if is_win else "🃏 Карта: **10 ♣️**. Следующая: **3 ❤️** (Неугадано!)."

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🃏 Сыграть ($1)", callback_data="mgame_hilo")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="mini_games")]
    ])
    await call.message.edit_text(f"🃏 **Выше-Ниже (Hi-Lo)**\n\n{res}", reply_markup=kb, parse_mode="Markdown")

# 5. CASES
@router.callback_query(F.data == "mgame_cases")
async def cb_mgame_cases(call: CallbackQuery):
    bet_amount = 1.0
    user = await get_user(call.from_user.id)
    if user["balance"] < bet_amount:
        await call.answer("❌ Недостаточно средств", show_alert=True)
        return

    is_win = await should_user_win(bet_amount, 4.0)
    win_amt = bet_amount * 4.0 if is_win else 0.2
    await record_bet(call.from_user.id, bet_amount, win_amt)

    res = f"📦 Из сундука выпал множитель **x4.0**! Забрано: **${win_amt:.2f}**" if is_win else f"📦 Выпал множитель **x0.2**. Забрано: **${win_amt:.2f}**"

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📦 Открыть Кейс ($1)", callback_data="mgame_cases")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="mini_games")]
    ])
    await call.message.edit_text(f"📦 **Открытие Кейсов**\n\n{res}", reply_markup=kb, parse_mode="Markdown")

# ================= ADMIN PANEL =================
@router.message(Command("admin"))
async def cmd_admin(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return

    rtp = await get_rtp()
    async with aiosqlite.connect(DB_FILE) as db:
        async with db.execute("SELECT COUNT(*), SUM(balance) FROM users") as c:
            u_count, total_bal = await c.fetchone()
        async with db.execute("SELECT value FROM settings WHERE key = 'total_house_profit'") as c:
            prof_row = await c.fetchone()
            profit = float(prof_row[0]) if prof_row else 0.0

    text = (
        f"⚙️ **Панель Администратора**\n\n"
        f"👥 Всего пользователей: `{u_count}`\n"
        f"💰 Общий баланс игроков: `${total_bal or 0:.2f}`\n"
        f"📈 **Чистый профит заведения:** `${profit:.2f}`\n"
        f"🎯 Текущий RTP ботa: **{rtp}%** (Шанс отдачи)\n\n"
        f"Команды админа:\n"
        f"• `/setrtp 60` - Установить RTP 60% (Чем ниже RTP, тем больше профит бота)\n"
        f"• `/givebal ID SUM` - Начислить баланс"
    )
    await message.answer(text, parse_mode="Markdown")

@router.message(Command("setrtp"))
async def cmd_setrtp(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    try:
        val = float(message.text.split()[1])
        await set_rtp(val)
        await message.answer(f"✅ Настройки сохранены! Новый RTP казино: **{val}%**")
    except Exception:
        await message.answer("❌ Использование: `/setrtp 70`")

@router.message(Command("givebal"))
async def cmd_givebal(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    try:
        parts = message.text.split()
        uid = int(parts[1])
        amount = float(parts[2])
        await update_balance(uid, amount)
        await message.answer(f"✅ Пользователю `{uid}` начислено **${amount:.2f}**")
    except Exception:
        await message.answer("❌ Использование: `/givebal 123456789 50`")

# ================= MAIN RUNNER =================
async def main():
    await init_db()
    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)

    logging.info("🚀 Бот Казино успешно запущен и готов к работе!")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
from aiohttp import web

async def handle(request):
    return web.Response(text="Bot is running!")

async def main():
    await init_db()
    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)

    # Добавляем веб-сервер для Render
    app = web.Application()
    app.router.add_get("/", handle)
    runner = web.AppRunner(app)
    await runner.setup()
    import os
    port = int(os.environ.get("PORT", 10000))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()

    logging.info("🚀 Бот запущен!")
    await dp.start_polling(bot)
