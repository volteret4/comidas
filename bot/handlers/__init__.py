from telegram.ext import Application

from . import dishes, music, planning, shopping


def register_handlers(application: Application) -> None:
    dishes.register(application)
    planning.register(application)
    shopping.register(application)
    music.register(application)
