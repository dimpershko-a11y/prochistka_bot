from aiogram.fsm.state import State, StatesGroup


class OrderForm(StatesGroup):
    object_type = State()
    service_type = State()
    area = State()
    addons = State()
    date = State()
    custom_date = State()
    address = State()
    travel = State()
    travel_km = State()
    contact = State()
    comment = State()
    extra_question = State()
    attachments = State()
    confirm = State()


class ReviewForm(StatesGroup):
    text = State()


class ProblemForm(StatesGroup):
    text = State()


class ChatForm(StatesGroup):
    first_message = State()
