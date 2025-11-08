# app/states.py
from aiogram.fsm.state import StatesGroup, State

class Auth(StatesGroup):
    collecting_name = State()
    collecting_shift = State()
    collecting_pre_comment = State()  # опциональный комментарий перед началом

class Diagnostic(StatesGroup):
    collecting_plate = State()
    collecting_mileage = State()
    asking_question = State()
    waiting_photos = State()
    waiting_note = State()
    review = State()
    paused = State()

class Manager(StatesGroup):
    waiting_date_from = State()
    waiting_date_to = State()
    waiting_plate_substr = State()
    waiting_report_id = State()

class Profile(StatesGroup):
    editing_name = State()
    editing_shift = State()
    editing_note = State()