from django.db import models

# Create your models here.
class User(models.Model):
    user_id=models.AutoField(primary_key=True)
    user_name=models.CharField(max_length=10)
    user_mobile=models.BigIntegerField(unique=True,null=False)
    user_password=models.CharField(max_length=10)
    def __str__(self):
        return self.user_name
    
class screen(models.Model):
    s_id=models.AutoField(primary_key=True)
    s_name=models.CharField(max_length=20,null=True)
    s_type=models.CharField(max_length=20)
    seat_type=models.CharField(max_length=30,null=True)

    seat_no=models.CharField(max_length=5,null=True)
    is_available=models.BooleanField(max_length=5,null=True)
    def __str__(self):
        return self.s_name

class show(models.Model):
    show_id=models.AutoField(primary_key=True)
    start_time=models.TimeField()
    end_time=models.TimeField()
    is_available=models.BooleanField()



class Movie(models.Model):
    id=models.AutoField(primary_key=True)
    name = models.CharField(max_length=200)
    production = models.CharField(max_length=200)
    actor = models.CharField(max_length=200, blank=True, null=True)
    actress = models.CharField(max_length=200, blank=True, null=True)
    trailer = models.URLField(max_length=500)  
    description = models.TextField(blank=True, null=True)
    language = models.CharField(max_length=50, choices=[
        ("Hindi", "Hindi"),
        ("English", "English"),
        ("Gujarati", "Gujarati"),
        ("Tamil", "Tamil"),
        ("Telugu", "Telugu"),
        ("Kannada", "Kannada"),
        ("Malayalam", "Malayalam"),
        ("Punjabi", "Punjabi"),
    ])
    movie_image = models.ImageField(upload_to="movies/") 
    release_date = models.DateField()
    is_active = models.BooleanField(default=True)
    
    def __str__(self):
        return f"{self.name} ({self.language})"
    
class Seats(models.Model):
    s_id=models.AutoField(primary_key=True)
    s_name=models.CharField(max_length=100)


class SetPrice(models.Model):  
    p_id = models.AutoField(primary_key=True)
    show_id = models.ForeignKey(show, on_delete=models.CASCADE)
    s_id=models.ForeignKey(Seats,on_delete=models.CASCADE)
    s_name = models.CharField(max_length=100)
    m_id=models.ForeignKey(Movie,on_delete=models.CASCADE)

    # e.g., Silver, Gold, Platinum
    price = models.IntegerField()
    end_date = models.DateField(null=True, blank=True)
    available = models.BooleanField(default=True)

class Booking(models.Model):
    STATUS_CHOICES = [
        ("CONFIRMED", "CONFIRMED"),
        ("CANCELLED", "CANCELLED"),
    ]

    id = models.AutoField(primary_key=True)
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    show_date = models.DateField()
    total_amount = models.IntegerField(default=0)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default="CONFIRMED")

    def __str__(self):
        return f"Booking #{self.id} on {self.show_date}"


class BookingItem(models.Model):
    id = models.AutoField(primary_key=True)
    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="items")
    # tie each seat to the exact pricing row used (movie+screen+show+seat type)
    set_price = models.ForeignKey(SetPrice, on_delete=models.PROTECT)
    seat_no = models.CharField(max_length=10)  # e.g., "F1"
    price = models.IntegerField()

    class Meta:
        unique_together = ("booking", "seat_no")

    def __str__(self):
        return f"{self.seat_no} - ₹{self.price}"


class Feedback(models.Model):
    RATING_CHOICES = [(i, str(i)) for i in range(1, 6)]  # 1 to 5 stars

    id = models.AutoField(primary_key=True)
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name="feedbacks")
    booking = models.ForeignKey(Booking, on_delete=models.SET_NULL, null=True, blank=True, related_name="feedbacks")
    
    rating = models.IntegerField(choices=RATING_CHOICES)
   
class Recommendation(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='recommendations',null=True)
    recommended_ids = models.JSONField(default=list)
    updated_at = models.DateTimeField(auto_now=True)


class ContactMessage(models.Model):
    first_name = models.CharField(max_length=50)
    last_name = models.CharField(max_length=50)
    email = models.EmailField()
    phone = models.CharField(max_length=15)
    message = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.first_name} {self.last_name} - {self.email}"