from aiogram.fsm.state import State, StatesGroup


class OrderForm(StatesGroup):
    waiting_name = State()
    waiting_phone = State()
    waiting_order = State()
    confirmation = State()
