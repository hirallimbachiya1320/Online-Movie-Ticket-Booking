from django.contrib import admin
from .models import User,screen,show,Movie,Seats,SetPrice
# Register your models here.
admin.site.register(User)
admin.site.register(screen)
admin.site.register(show)
admin.site.register(Movie)
admin.site.register(Seats)
admin.site.register(SetPrice)