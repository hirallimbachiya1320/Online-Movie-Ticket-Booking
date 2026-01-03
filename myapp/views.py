import random, time, re, requests, io, base64
from datetime import date, datetime, timedelta

from django.shortcuts import render, redirect
from django.http import HttpResponse, JsonResponse
from django.contrib import messages
from django.utils import timezone
from django.db.models import Count, Q, Sum
from django.db import transaction, models
from django.utils.dateparse import parse_time, parse_date
from django.utils.timezone import now, localtime
from django.views.decorators.cache import never_cache
from django.db.models import Avg
from twilio.rest import Client
from django.conf import settings

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image as RLImage
)
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors

from PIL import Image as PILImage  # only if needed elsewhere

from .models import User, screen, show, Movie, SetPrice, Seats, Booking, BookingItem, Feedback




OTP_STORE = {} 
today = date.today()
FAST2SMS_API_KEY = "2nPOE9XyaNLf0u3GIlVGV22ntVqh6KPJrRbQCtYyWw7WFG7wFF9kDETBIFcs"

def send_otp_sms(mobile, otp):
    url = "https://www.fast2sms.com/dev/bulkV2"
    payload = {
        "sender_id": "TXTIND",
        "message": f"OTP for forgot password is {otp}. Valid for 1 minute.",
        "route": "q",
        "numbers": mobile
    }
    headers = {
        "authorization": FAST2SMS_API_KEY,
        "Content-Type": "application/x-www-form-urlencoded"
    }

    try:
        response = requests.post(url, data=payload, headers=headers)
        data = response.json()
        if data.get("return") == True:
            return {"return": True}
        else:
            return {"return": False, "message": data.get("message")}
    except Exception as e:
        return {"return": False, "message": str(e)}


# ========== FORGOT PASSWORD ==========
def forgot_password(request):
    msg = ""
    if request.method == "POST":
        mobile = request.POST.get("mobile")

        # Check if user exists
        try:
            user = User.objects.get(user_mobile=mobile)
        except User.DoesNotExist:
            msg = "Mobile number not registered."
            return render(request, "forgot_password.html", {"msg": msg})

        # Generate OTP
        otp = random.randint(1000, 9999)
        OTP_STORE[mobile] = {"otp": otp, "time": time.time()}

        # Send OTP via SMS
        result = send_otp_sms(mobile, otp)
        if result.get("return"):
            request.session["mobile"] = mobile
            return redirect("verify_otp")  # msg will show in verify_otp page
        else:
            msg = f"Failed to send OTP: {result.get('message')}"

    return render(request, "forgot_password.html", {"msg": msg})


# ========== RESEND OTP ==========
def resend_otp(request):
    msg = ""
    mobile = request.session.get("mobile")
    if not mobile:
        return redirect("forgot_password")

    otp = random.randint(1000, 9999)
    OTP_STORE[mobile] = {"otp": otp, "time": time.time()}

    result = send_otp_sms(mobile, otp)
    if result.get("return"):
        msg = "New OTP sent (valid for 1 min)."
    else:
        msg = f"Failed to resend OTP: {result.get('message')}"

    return render(request, "verify_otp.html", {"msg": msg})


# ========== VERIFY OTP ==========
def verify_otp(request):
    msg = ""
    mobile = request.session.get("mobile")
    if not mobile:
        return redirect("forgot_password")

    if request.method == "POST":
        entered_otp = request.POST.get("otp")
        data = OTP_STORE.get(mobile)

        if not data:
            msg = "OTP expired. Try again."
            return render(request, "verify_otp.html", {"msg": msg})

        if time.time() - data["time"] > 60:  # 1 min expiry
            OTP_STORE.pop(mobile, None)
            msg = " OTP expired. Request new one."
            return render(request, "verify_otp.html", {"msg": msg})

        if str(data["otp"]) == entered_otp:
            OTP_STORE.pop(mobile, None)
            return redirect("reset_password")
        else:
            msg = " Invalid OTP"

    return render(request, "verify_otp.html", {"msg": msg})


# ========== RESET PASSWORD ==========
import re

def reset_password(request):
    msg = ""
    mobile = request.session.get("mobile")
    if not mobile:
        return redirect("forgot_password")

    if request.method == "POST":
        new_pass = request.POST.get("password")
        confirm_pass = request.POST.get("confirm_password")

        if new_pass != confirm_pass:
            msg = "Passwords do not match"
            return render(request, "reset_password.html", {"msg": msg})

        # Strong password check in a single line
        if not re.match(r'^(?=.*[a-z])(?=.*[A-Z])(?=.*\d)(?=.*[!@#$%^&*()_\-+=])[A-Za-z\d!@#$%^&*()_\-+=]{8,}$', new_pass):
            msg = " Password must be at least 8 characters long, include uppercase, lowercase, number, and special character"
            return render(request, "reset_password.html", {"msg": msg})

        try:
            user = User.objects.get(user_mobile=mobile)
            user.user_password = new_pass  
            user.save()
            del request.session['mobile']
            msg = " Password reset successfully. Please login."
            return redirect("login")
        except User.DoesNotExist:
            msg = "User not found"

    return render(request, "reset_password.html", {"msg": msg})

# ========== MAIN PAGES ==========
@never_cache
def index(request):
    today = timezone.now().date()
    target_date = today + timedelta(days=3)

    # ------------------- Valid Movies -------------------
    valid_prices = SetPrice.objects.filter(
        Q(available=True, end_date__isnull=True) | 
        Q(available=False, end_date__gte=target_date)
    )
    valid_movie_ids = valid_prices.values_list('m_id', flat=True).distinct()

    # Released movies
    movie = Movie.objects.filter(
        release_date__lte=today,
        id__in=valid_movie_ids
    )

    # Upcoming movies
    movie1 = Movie.objects.filter(
        release_date__gt=today,
        id__in=valid_movie_ids
    )

    # ------------------- User Recommendations -------------------
    recommendations = []

    # Check if user is logged in via session
    user_id = request.session.get("userid")
    if user_id:
        user_obj = User.objects.filter(user_id=user_id).first()
        if user_obj:
            # Get the Recommendation object
            rec = getattr(user_obj, 'recommendations', None)
            if rec and rec.recommended_ids:
                # Only include recommended movies that are valid
                valid_rec_ids = [mid for mid in rec.recommended_ids if mid in valid_movie_ids]
                if valid_rec_ids:
                    movies_qs = Movie.objects.filter(id__in=valid_rec_ids)
                    for movie_obj in movies_qs:
                        recommendations.append({
                            'id': movie_obj.id,
                            'name': movie_obj.name,
                            'movie_image': movie_obj.movie_image.url if movie_obj.movie_image else '/static/images/default.jpg',
                            'release_date': movie_obj.release_date,
                            'language': movie_obj.language,
                        })

    return render(request, "index.html", {
        'movie': movie,
        'movie1': movie1,
        'recommendations': recommendations
    })
from django.shortcuts import render, redirect
from django.contrib import messages
from .models import ContactMessage
def contact(request):
    if request.method == 'POST':
        fname = request.POST.get('fname', '').strip()
        lname = request.POST.get('lname', '').strip()
        email = request.POST.get('email', '').strip()
        phone = request.POST.get('phone', '').strip()
        message_text = request.POST.get('message', '').strip()

        # Validation
        if not fname or not lname or not email or not phone or not message_text:
            messages.error(request, "All fields are required!")
            return redirect('contact')

        # Email validation
        if not re.match(r"[^@]+@[^@]+\.[^@]+", email):
            messages.error(request, "Invalid email address!")
            return redirect('contact')

        # Mobile number validation (allow 10 digits)
        if not re.match(r"^\d{10}$", phone):
            messages.error(request, "Mobile number must be 10 digits!")
            return redirect('contact')

        # Save the message
        ContactMessage.objects.create(
            first_name=fname,
            last_name=lname,
            email=email,
            phone=phone,
            message=message_text
        )

        messages.success(request, "Your message has been sent successfully!")
        return redirect('contact')

    return render(request, 'contactus.html')
import io
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from datetime import timedelta, date
from django.http import FileResponse
from django.db.models import Q
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image as RLImage
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors

from .models import Feedback, Movie, SetPrice


def generate_feedback_report(request):
    today = date.today()
    cutoff_date = today + timedelta(days=3)

    # Fetch valid prices
    valid_prices = SetPrice.objects.filter(
        Q(available=True, end_date__isnull=True) |
        Q(available=False, end_date__gte=cutoff_date)
    )

    # Get movies with valid prices
    current_movies = Movie.objects.filter(id__in=valid_prices.values('m_id_id')).distinct()

    movie_names = []
    avg_ratings = []
    data_table = [['Movie Name', 'Average Rating', 'Total Feedbacks']]

    for movie in current_movies:
        feedbacks = Feedback.objects.filter(movie=movie)
        if feedbacks.exists():
            avg_rating = sum(f.rating for f in feedbacks) / feedbacks.count()
            movie_names.append(movie.name)
            avg_ratings.append(avg_rating)
            data_table.append([movie.name, f"{avg_rating:.2f}", feedbacks.count()])

    # If no feedback exists
    if not movie_names:
        movie_names = ['No Current Movie']
        avg_ratings = [0]
        data_table.append(['No Data', '-', '-'])

    # Create bar chart with different colors for each movie
    plt.figure(figsize=(8, 4))
    colors_list = plt.cm.tab20.colors  # 20 distinct colors
    bar_colors = [colors_list[i % len(colors_list)] for i in range(len(movie_names))]
    bars = plt.bar(movie_names, avg_ratings, color=bar_colors)

    plt.xlabel("Movies")
    plt.ylabel("Average Rating")
    plt.title("Feedback Report (Current Movies)")
    plt.ylim(0, 5)
    plt.xticks(rotation=30, ha='right')

    for bar in bars:
        plt.text(
            bar.get_x() + bar.get_width() / 2,
            bar.get_height() + 0.05,
            f"{bar.get_height():.1f}",
            ha='center',
            fontsize=8
        )

    buf_chart = io.BytesIO()
    plt.tight_layout()
    plt.savefig(buf_chart, format='png')
    plt.close()
    buf_chart.seek(0)

    # Build PDF
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4)
    elements = []

    styles = getSampleStyleSheet()
    title = Paragraph("<b>🎬 Feedback Report (Current Movies)</b>", styles['Title'])
    elements.append(title)
    elements.append(Spacer(1, 12))

    # Add chart image directly from BytesIO
    img = RLImage(buf_chart, width=400, height=200)
    elements.append(img)
    elements.append(Spacer(1, 20))

    # Add table with feedback data
    table = Table(data_table, colWidths=[200, 100, 100])
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#e83e8c')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, 0), 11),
        ('BOTTOMPADDING', (0, 0), (-1, 0), 10),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
    ]))
    elements.append(table)

    doc.build(elements)

    buffer.seek(0)
    return FileResponse(buffer, as_attachment=True, filename='feedback_report.pdf')
def movie_details(request, id):
    movie = Movie.objects.filter(id=id).first()

    # Calculate average rating
    avg_rating = Feedback.objects.filter(movie=movie).aggregate(avg=Avg('rating'))['avg']

    if avg_rating is None:
        avg_rating = None  # No feedback
    else:
        avg_rating = round(avg_rating, 1)  # Round to 1 decimal

    # Calculate stars for template
    full_stars = int(avg_rating) if avg_rating else 0
    empty_stars = 5 - full_stars if avg_rating else 0

    context = {
        'movie': movie,
        'avg_rating': avg_rating,
        'full_stars': range(full_stars),
        'empty_stars': range(empty_stars),
    }

    return render(request, 'movie_details.html', context)
def select_details(request, id):
    if not request.session.get("userid"):
        return redirect("login")

    today = date.today()
    current_time = localtime(now()).time()
    movie = Movie.objects.filter(id=id).first()

    if not movie:
        return render(request, "movie_details.html", {"msg": "Movie not found"})

    if movie.release_date > today + timedelta(days=3):
        msg = "Booking is not started"
        return render(request, "movie_details.html", {"movie": movie, "msg": msg})

    today_date = today
    next_date = today + timedelta(days=1)
    day_after_date = today + timedelta(days=2)

    selected_date = request.GET.get("date")
    screen_slots = []

    if selected_date:
        selected_date_obj = date.fromisoformat(selected_date)
        qs = SetPrice.objects.filter(m_id=movie, available=True).select_related("show_id")
        if selected_date_obj == today_date:
            qs = qs.filter(show_id__start_time__gt=current_time)

        screen_slots = (
            qs.values("s_name", "show_id__start_time", "show_id__end_time")
              .order_by("s_name", "show_id__start_time")
              .distinct()
        )

    return render(
        request,
        "show_times.html",
        {
            "movie": movie,
            "today_date": today_date,
            "next_date": next_date,
            "day_after_date": day_after_date,
            "selected_date": selected_date,
            "screen_slots": screen_slots,
        },
    )

# Seat selection page
def seat_selection(request):
    if request.method == "POST":
        selected_date   = request.POST.get("selected_date")
        selected_screen = request.POST.get("selected_screen")
        selected_slot   = request.POST.get("selected_slot")
        selected_movie  = request.POST.get("selected_movie")

        # Parse start time
        start_time_obj = None
        if selected_slot:
            try:
                start_time_str = selected_slot.split(' - ')[0].strip()
                start_time_obj = show.objects.filter(start_time=start_time_str).first()
            except Exception:
                start_time_obj = None

        show_obj  = start_time_obj
        movie_obj = Movie.objects.filter(name=selected_movie).first() if selected_movie else None

        # Seat map
        all_columns = {}
        seat_types = ["Front", "Middle", "Balcony"]
        for s_type in seat_types:
            seats_qs = screen.objects.filter(
                s_name=selected_screen,
                seat_type=s_type
            ).order_by("seat_no")

            seat_list = list(seats_qs.values("seat_no", "seat_type"))
            chunk_size = 10
            grouped = [seat_list[i:i+chunk_size] for i in range(0, len(seat_list), chunk_size)]
            all_columns[s_type] = grouped

        # Seat prices
        prices = {"Front":0, "Middle":0, "Balcony":0}
        set_prices = []
        if show_obj and movie_obj and selected_screen:
            seat_type_objs = {s.s_name:s for s in Seats.objects.filter(s_name__in=seat_types)}
            for s_type in seat_types:
                sp = SetPrice.objects.filter(
                    show_id=show_obj,
                    s_name=selected_screen,
                    m_id=movie_obj,
                    s_id=seat_type_objs.get(s_type)
                ).first()
                if sp:
                    set_prices.append(sp)
                    prices[s_type] = sp.price

        # Compute booked seats
        booked_seats = set()
        if selected_date and set_prices:
            booked_seats = set(
                BookingItem.objects.filter(
                    booking__show_date=selected_date,
                    booking__status="CONFIRMED",
                    set_price__in=set_prices
                ).values_list("seat_no", flat=True)
            )

        # Mark sold
        for s_type, columns in all_columns.items():
            for col in columns:
                for seat in col:
                    seat["is_sold"] = seat["seat_no"] in booked_seats

        return render(request, "seat_sel.html", {
            "selected_date": selected_date,
            "selected_screen": selected_screen,
            "selected_slot": selected_slot,
            "selected_movie": selected_movie,
            "all_columns": all_columns,
            "prices": prices,
            "RAZORPAY_KEY_ID": settings.RAZORPAY_KEY_ID
        })

    return render(request, "seat_sel.html", {
        "prices": {"Front":0, "Middle":0, "Balcony":0}
    })

def booking_list(request):
    if not request.session.get('admin'):
        return redirect('admin')
    

    # Get all bookings
    bookings = Booking.objects.all().order_by("-id")

    # Filter for non-admin users
    if not request.session.get("admin"):
        bookings = bookings.filter(user_id=request.session["userid"])

    # Prefetch booking items and their set_price for easy access
    for booking in bookings:
        booking.items_list = BookingItem.objects.filter(booking=booking).select_related("set_price")

    return render(request, "booking_list.html", {"bookings": bookings})

def about(request):
    context = {
        'total_movies': Movie.objects.count(),
        'total_users': User.objects.count(),
        'total_feedback': Feedback.objects.count(),
        'total_bookings': Booking.objects.count(),
    }
    return render(request, 'about.html', context)

def showmovie(request):
    if not request.session.get('admin'):
        return redirect('admin')
    movies = Movie.objects.all()
    return render(request,"showmovie.html",{'movies':movies})
def movies(request):
    today = timezone.now().date()  # current date
    languages = ["Hindi", "English", "Gujarati", "Tamil", "Telugu", "Kannada", "Malayalam", "Punjabi"]
    selected_languages = []
    selected_type = ''
    selected_formats = []

    # Start with all active movies
    movies = Movie.objects.filter(
        Q(setprice__end_date__gte=today) | Q(setprice__end_date__isnull=True)
    ).distinct()


    if request.method == "POST":
        selected_languages = request.POST.getlist('language')
        selected_type = request.POST.get('type', '')
        selected_formats = request.POST.getlist('format')

        # Apply filters cumulatively
        if selected_languages:
            movies = movies.filter(language__in=selected_languages)

        if selected_type == 'recent':
            movies = movies.filter(release_date__lte=today).order_by('-release_date')
        elif selected_type == 'upcoming':
            movies = movies.filter(release_date__gt=today).order_by('release_date')

        if selected_formats:
            movies = movies.filter(format__in=selected_formats)

    context = {
        'movies': movies,
        'languages': languages,
        'selected_languages': selected_languages,
        'selected_type': selected_type,
        'selected_formats': selected_formats,
    }

    return render(request, 'movies.html', context)
from django.shortcuts import render, redirect
from django.conf import settings
from twilio.rest import Client
from .models import Movie, User

def addmovie(request):
    if request.method == "POST":
        # ---------------- Get form data -----------------
        name = request.POST.get("name")
        production = request.POST.get("production")
        actor = request.POST.get("actor")
        actress = request.POST.get("actress")
        description = request.POST.get("description")
        language = request.POST.get("language")
        release_date = request.POST.get("release_date")
        movie_image = request.FILES.get("movie_image")

        # ---------------- Create Movie ------------------
        movie = Movie.objects.create(
            name=name,
            production=production,
            actor=actor,
            actress=actress,
            description=description,
            language=language,
            release_date=release_date,
            movie_image=movie_image,
            is_active=True
        )
        print(f"[INFO] Movie '{movie.name}' added successfully.")

        # ---------------- Prepare WhatsApp ----------------
        try:
            client = Client(settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN)
            sender_number = settings.WHATSAPP_PHONE_NUMBER  # sandbox number

            # Trim description for WhatsApp
            trimmed_desc = (movie.description[:150] + '...') if movie.description and len(movie.description) > 150 else movie.description

            # WhatsApp message text
            message_body = f"""
📣 *New Movie Released!* 📣

🎬 *{movie.name}*

🏢 Production: {movie.production}  
🎭 Actor: {actor}  
🎭 Actress: {actress}  
🌐 Language: {language}  
📅 Release Date: {release_date}  



Book your tickets now from *MYSHOWZ*! 🎟️
"""

            # Get all users with valid mobile numbers
            users = User.objects.filter(user_mobile__isnull=False)

            for user in users:
                try:
                    # Use country code +91 for India, adjust if needed
                    recipient_number = f'whatsapp:+91{user.user_mobile}'
                    client.messages.create(
                        body=message_body,
                        from_=sender_number,
                        to=recipient_number
                    )
                    print(f"[SUCCESS] Message sent to {user.user_name} ({user.user_mobile})")
                except Exception as e:
                    print(f"[ERROR] Failed to send message to {user.user_name} ({user.user_mobile}): {e}")

        except Exception as e:
            print(f"[ERROR] WhatsApp sending failed globally: {e}")

        # ---------------- Redirect after success ----------------
        return redirect("showmovie")

    return render(request, "addmovie.html")

def editmovie(request, id):
    movie = Movie.objects.filter(id=id).first()

    if request.method == "POST":
        movie.name = request.POST.get("name")
        movie.production = request.POST.get("production")
        movie.actor = request.POST.get("actor")
        movie.actress = request.POST.get("actress")
        movie.trailer = request.POST.get("trailer")
        movie.description = request.POST.get("description")
        movie.language = request.POST.get("language")
        movie.release_date = request.POST.get("release_date")

        # If user uploads a new image, replace old one
        if "movie_image" in request.FILES:
            movie.image = request.FILES["movie_image"]

        movie.save()
        return redirect("showmovie")  # Redirect back to movie list page

    return render(request, "editmovie.html", {"movie": movie})

# ========== LOGIN ==========
@never_cache
def login(request):
    if request.session.get("userid"):
        del request.session['userid']
        del request.session['username']
        del request.session['usermobile']
        
        return render(request, "login.html")

    if request.method == "POST":
        mobile = request.POST.get('mobile', '').strip()
        password = request.POST.get('password', '').strip()

        if not mobile.isdigit() or len(mobile) != 10:
            return render(request, "login.html", {
                "msg_mobile": "Mobile number must be exactly 10 digits.",
                "mobile": mobile
            })

        user = User.objects.filter(user_mobile=mobile, user_password=password).first()
        if user:
            request.session['userid'] = user.user_id
            request.session['username'] = user.user_name
            request.session['usermobile'] = user.user_mobile
            return redirect("index")
        else:
            return render(request, "login.html", {
                "msg": "Invalid Mobile/Password",
                "mobile": mobile
            })

    return render(request, "login.html")


# ========== REGISTER ==========
def register(request):
    if request.method == "POST":
        name = request.POST['name']
        mobile = request.POST['mobile']
        password = request.POST['password']
        cpassword = request.POST['cpassword']
        user = User.objects.filter(user_mobile=mobile).first()

        if not re.match("^[A-Za-z]+$", name):
            return render(request, "register.html", {'msg_name': "Name contains only letters"})
        elif not mobile.isdigit() or len(mobile) != 10:
            return render(request, "register.html", {'msg_mobile': "Mobile must be exactly 10 digits."})
        elif user:
            return render(request, "register.html", {'msg_mobile': "Already registered."})
        elif not re.match(r'^(?=.*[a-z])(?=.*[A-Z])(?=.*\d)(?=.*[!@#$%^&*()_\-+=])[A-Za-z\d!@#$%^&*()_\-+=]{8,}$', password):
            return render(request, "register.html", {'msg_password': "Password must be at least 8 characters, include uppercase, lowercase, number, and special character"})
        elif password != cpassword:
            return render(request, "register.html", {'msg_compare': "Passwords do not match"})
        else:
            User.objects.create(
                user_name=name,
                user_mobile=mobile,
                user_password=password,
            )
            return redirect("login")

    return render(request, "register.html")

def download_language_report(request):
    # 1️⃣ Aggregate data by language
    data = (
        BookingItem.objects
        .filter(booking__status="CONFIRMED")
        .values("set_price__m_id__language")
        .annotate(total_collection=Sum("price"))
    )

    labels = [d["set_price__m_id__language"] for d in data]
    values = [float(d["total_collection"]) for d in data]

    # 2️⃣ Create Pie Chart
    fig, ax = plt.subplots(figsize=(5, 5))
    wedges, texts, autotexts = ax.pie(
        values,
        labels=None,  # legend instead of inline labels
        autopct="%1.1f%%",
        startangle=90
    )
    ax.set_title("Language vs Total Collection")
    ax.legend(
        wedges,
        labels,
        title="Languages",
        loc="center left",
        bbox_to_anchor=(1, 0, 0.5, 1)
    )

    # Save chart image to buffer
    img_buffer = io.BytesIO()
    plt.tight_layout()
    plt.savefig(img_buffer, format="png")
    plt.close(fig)
    img_buffer.seek(0)

    # 3️⃣ Build PDF
    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = 'attachment; filename="language_collection_report.pdf"'

    doc = SimpleDocTemplate(response, pagesize=A4)
    styles = getSampleStyleSheet()
    story = []

    # PDF Header
    story.append(Paragraph("<b>MYShows</b>", styles["Title"]))
    story.append(Paragraph(f"Created at: {datetime.now().strftime('%d-%m-%Y %H:%M:%S')}", styles["Normal"]))
    story.append(Spacer(1, 20))

    # Chart
    story.append(Paragraph("<b>Language vs Total Collection</b>", styles["Heading2"]))
    story.append(Spacer(1, 10))
    story.append(RLImage(img_buffer, width=350, height=350))
    story.append(Spacer(1, 20))

    # Table Data
    table_data = [["Language", "Collection (₹)"]] + [
        [labels[i], f"{values[i]:,.2f}"] for i in range(len(labels))
    ]
    table = Table(table_data, colWidths=[200, 150])
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.grey),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.whitesmoke),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
    ]))
    story.append(table)

    doc.build(story)
    return response


# ---------------------------------------------------------------------------------
# 🎬 MOVIE-WISE COLLECTION REPORT
# ---------------------------------------------------------------------------------
def download_movie_collection_report(request):
    # 1️⃣ Aggregate movie-wise data
    data = (
        BookingItem.objects
        .filter(booking__status="CONFIRMED")
        .values("set_price__m_id__name")
        .annotate(total=Sum("price"))
        .order_by("total")
    )

    movie_names = [d["set_price__m_id__name"] for d in data]
    totals = [float(d["total"]) for d in data]

    # 2️⃣ Horizontal Bar Chart
    custom_colors = [
        "#FF9999", "#66B3FF", "#99FF99", "#FFCC99",
        "#FFD700", "#FF69B4", "#87CEEB", "#90EE90", "#FFA07A"
    ]
    bar_colors = [custom_colors[i % len(custom_colors)] for i in range(len(movie_names))]

    fig, ax = plt.subplots(figsize=(8, 5))
    ax.barh(movie_names, totals, color=bar_colors, edgecolor="black")
    ax.set_xlabel("Total Collection (₹)")
    ax.set_ylabel("Movies")
    ax.set_title("Movie Wise Total Collection")
    ax.grid(axis="x", linestyle="--", alpha=0.6)

    img_buffer = io.BytesIO()
    plt.tight_layout()
    plt.savefig(img_buffer, format="png")
    plt.close(fig)
    img_buffer.seek(0)

    # 3️⃣ Build PDF
    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = 'attachment; filename="movie_collection_report.pdf"'

    doc = SimpleDocTemplate(response, pagesize=A4)
    styles = getSampleStyleSheet()
    story = []

    # Header
    story.append(Paragraph("<b>MYShows</b>", styles["Title"]))
    story.append(Paragraph(
        f"Movie Wise Collection Report<br/>Created at: {datetime.now():%d-%m-%Y %H:%M:%S}",
        styles["Normal"]
    ))
    story.append(Spacer(1, 20))

    # Add chart
    story.append(RLImage(img_buffer, width=500, height=300))
    story.append(Spacer(1, 20))

    # 4️⃣ Table
    table_data = [["Movie", "Total Collection (₹)"]] + [
        [movie_names[i], f"{totals[i]:,.2f}"] for i in range(len(movie_names))
    ]
    table = Table(table_data, colWidths=[250, 150])
    table.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
    ]))
    story.append(table)

    doc.build(story)
    return response

# ========== LOGOUT ==========
def logout(request):
    del request.session['userid']
    del request.session['username']
    del request.session['usermobile']
    return redirect("login")


# ========== CHANGE PASSWORD ==========
def changepassword(request):
    if not request.session.get("userid"):
        return redirect("login")

    if request.method == "POST":
        password = request.POST["password"]
        cpassword = request.POST["cpassword"]
        cnpassword = request.POST["cnpassword"]
        user = User.objects.filter(user_id=request.session["userid"]).first()

        if password != user.user_password:
            return render(request, "changepassword.html", {'msgold': "Wrong old password"})
        elif not re.match(r'^(?=.*[a-z])(?=.*[A-Z])(?=.*\d)(?=.*[!@#$%^&*()_\-+=])[A-Za-z\d!@#$%^&*()_\-+=]{8,}$', cpassword):
            return render(request, "changepassword.html", {'msg_password': "Password must be at least 8 characters, include uppercase, lowercase, number, and special character"})
        
        elif cpassword != cnpassword:
            return render(request, "changepassword.html", {'msg_compare': "Passwords do not match"})
        else:
            user.user_password = cpassword
            user.save()
            return redirect("login")

    return render(request, 'changepassword.html')


# ========== ADMIN & USER PAGES ==========
@never_cache
def aindex(request):
    if not request.session.get('admin'):
        return redirect('admin')

    context = {
        'total_users': User.objects.count(),
        'total_movies': Movie.objects.count(),
        'total_review': Feedback.objects.count(),
        'total_slots':show.objects.count(),
    }

    return render(request, "aindex.html", context)
def admin_logout(request):
    del request.session['admin']
    return redirect('admin')
@never_cache
def admin(request):
    if request.session.get('admin'):
        del request.session['admin']
        return redirect('admin')

    if request.method=="POST":
        if request.POST['email']=="admin@gmail.com" and request.POST['password']=="Admin@2003":
            request.session['admin']=request.POST['email']
            return redirect('aindex')
        else:
            msg="invalid email/password"
            return render(request,"admin.html",{'msg':msg})
    return render(request,"admin.html")
def auser(request):
    if not request.session.get('admin'):
        return redirect('admin')
    user=User.objects.all()
    return render(request, "auser.html",{'user':user})
def addprice(request, id):
    # Screens for dropdown
    s_name = screen.objects.filter(is_available=True).values('s_name').distinct()

    selected_screen = request.GET.get("screen")

    available_shows = None

    if selected_screen:
        # Shows already priced for this movie on this screen (avoid duplicates)
        existing_for_movie_screen = SetPrice.objects.filter(
            s_name=selected_screen,
            m_id_id=id,
            available=True
        ).values_list('show_id', flat=True)

        # Shows already taken by another movie on this screen (enforce one movie per screen+slot)
        blocked_on_screen = SetPrice.objects.filter(
            s_name=selected_screen,
            available=True
        ).exclude(
            m_id_id=id
        ).values_list('show_id', flat=True)

        exclude_ids = list(existing_for_movie_screen) + list(blocked_on_screen)

        available_shows = show.objects.filter(is_available=True).exclude(
            show_id__in=exclude_ids
        ) if exclude_ids else show.objects.filter(is_available=True)

    if request.method == "POST":
        selected_show = show.objects.get(pk=request.POST['show'])
        post_selected_screen = selected_screen or request.POST.get('screen')

        # Guard: slot already taken by another movie on this screen
        if SetPrice.objects.filter(
            s_name=post_selected_screen,
            show_id=selected_show,
            available=True
        ).exclude(m_id_id=id).exists():
            messages.error(request, "This time slot on the selected screen is already allocated to another movie.")
            return render(request, "addprice.html", {
                "s_name": s_name,
                "selected_screen": selected_screen,
                "available_shows": available_shows
            })

        # Optional: prevent duplicate allocation for same movie+screen+slot
        if SetPrice.objects.filter(
            s_name=post_selected_screen,
            show_id=selected_show,
            m_id_id=id,
            available=True
        ).exists():
            messages.info(request, "This movie is already allocated for this time slot on the selected screen.")
            return render(request, "addprice.html", {
                "s_name": s_name,
                "selected_screen": selected_screen,
                "available_shows": available_shows
            })

        fid = Seats.objects.filter(s_name="Front").first()
        mid = Seats.objects.filter(s_name="Middle").first()
        bid = Seats.objects.filter(s_name="Balcony").first()
        movie = Movie.objects.get(pk=id)

        SetPrice.objects.create(show_id=selected_show, s_id=fid, s_name=post_selected_screen, m_id=movie, price=request.POST['fprice'], available=True)
        SetPrice.objects.create(show_id=selected_show, s_id=mid, s_name=post_selected_screen, m_id=movie, price=request.POST['mprice'], available=True)
        SetPrice.objects.create(show_id=selected_show, s_id=bid, s_name=post_selected_screen, m_id=movie, price=request.POST['bprice'], available=True)
        return redirect('aindex')

    return render(request, "addprice.html", {
        "s_name": s_name,
        "selected_screen": selected_screen,
        "available_shows": available_shows
    })
def show_movie_details(request, id):
    movie = Movie.objects.get(pk=id)

    # Fetch ALL prices (both available & unavailable)
    prices = SetPrice.objects.filter(
        m_id=movie
    ).select_related("show_id", "s_id")

    grouped_data = {}
    for p in prices:
        key = (p.s_name, p.show_id_id, p.show_id.start_time, p.show_id.end_time)
        if key not in grouped_data:
            grouped_data[key] = {
                "screen": p.s_name,
                "show_id": p.show_id_id,
                "movie_id": movie.id,
                "time_slot": f"{p.show_id.start_time.strftime('%I:%M %p')} - {p.show_id.end_time.strftime('%I:%M %p')}",
                "movie": movie.name,
                "front": None,
                "middle": None,
                "balcony": None,
                "available": p.available,
                "end_date": p.end_date,
            }
        # Fill prices per seat type
        if p.s_id.s_name == "Front":
            grouped_data[key]["front"] = p.price
        elif p.s_id.s_name == "Middle":
            grouped_data[key]["middle"] = p.price
        elif p.s_id.s_name == "Balcony":
            grouped_data[key]["balcony"] = p.price

        # If any seat in group is available, mark group available
        if p.available:
            grouped_data[key]["available"] = True
            grouped_data[key]["end_date"] = None

    context = {
        "movie": movie,
        "price_data": grouped_data.values()
    }
    return render(request, "show_movie_details.html", context)
def update_price(request, screen, show_id, movie_id):
    movie = Movie.objects.get(pk=movie_id)
    set_prices = SetPrice.objects.filter(
        s_name=screen,
        show_id_id=show_id,
        m_id=movie
    )

    if request.method == "POST":
        for sp in set_prices:
            price_field = f"price_{sp.s_id.s_name}"
            available_field = f"available_{sp.s_id.s_name}"

            # update price
            sp.price = request.POST.get(price_field, sp.price)

            # update availability
            sp.available = available_field in request.POST
            print(sp.available)
            # if not available → set end_date = today + 3 days
            if  sp.available:
                sp.available=True
                sp.end_date = None
                
            else:
                
                sp.available=False
                sp.end_date = now().date() + timedelta(days=3)  # blank

            sp.save()

        return redirect("show_movie_details", movie_id)

    return render(request, "update_price.html", {
        "movie": movie,
        "set_prices": set_prices
    })

def edituser(request):
    return render(request, "edituser.html")


def deleteuser(request):
    return render(request, "deleteuser.html")


# ========== SCREEN MANAGEMENT ==========
def addscreen(request):
    if request.method == "POST":
        s_name = request.POST['s_name']
        s_type = request.POST['s_type']
        f_seat = int(request.POST['f_seats'])
        m_seat = int(request.POST['m_seats'])
        b_seat = int(request.POST['b_seats'])
        data=screen.objects.filter(s_name=s_name).first()
        if data:
            return render(request,"addscreen.html",{'data':"Screen is already available"})

        if f_seat not in [10, 20, 30] or m_seat not in [10, 20, 30] or b_seat not in [10, 20, 30]:
            return render(request, "addscreen.html", {'data': "Seat number must be 10, 20 or 30 only."})
        else:
            for i in range(1, f_seat + 1):
                screen.objects.create(s_type=s_type, s_name=s_name, seat_type="Front", seat_no=f"F{i}", is_available=True)

            for i in range(1, m_seat + 1):
                screen.objects.create(s_type=s_type, s_name=s_name, seat_type="Middle", seat_no=f"M{i}", is_available=True)

            for i in range(1, b_seat + 1):
                screen.objects.create(s_type=s_type, s_name=s_name, seat_type="Balcony", seat_no=f"B{i}", is_available=True)

            return redirect("showscreen")
    return render(request, "addscreen.html")
def showprice(request,id):
    return render(request,"showprice.html",{'id':id})


  
def showscreen(request):
    if not request.session.get('admin'):
        return redirect('admin')
    result = screen.objects.values('s_name', 's_type', 'is_available').annotate(
        front_seats=Count('s_id', filter=Q(seat_type="Front")),
        middle_seats=Count('s_id', filter=Q(seat_type="Middle")),
        balcony_seats=Count('s_id', filter=Q(seat_type="Balcony")),
    )
    return render(request, "showscreen.html", {'result': result})


def edit_screen(request, s_name):
    if request.method == "GET":
        result = screen.objects.filter(s_name=s_name).values(
            's_name', 's_type', 'is_available'
        ).annotate(
            front_seats=Count('s_id', filter=Q(seat_type="Front")),
            middle_seats=Count('s_id', filter=Q(seat_type="Middle")),
            balcony_seats=Count('s_id', filter=Q(seat_type="Balcony")),
        ).order_by('s_name')[0]
        return render(request, "edit_screen.html", {"result": result})
    else:
        new_type = request.POST.get("s_type")
        is_available = request.POST.get("is_available") == "on"
        screen.objects.filter(s_name=s_name).update(s_type=new_type, is_available=is_available)
        return redirect("showscreen")

def addtime(request):
    if request.method == "POST":
        start = parse_time(request.POST['start_time'])
        end   = parse_time(request.POST['end_time'])

        if show.objects.filter(start_time__lt=end, end_time__gt=start).exists():
            return render(request, "addtime.html",
                          {"data": "Time slot already exists."})

        show.objects.create(start_time=start, end_time=end, is_available=True)
        return redirect("showtime")

    return render(request, "addtime.html")

def showtime(request):
    if not request.session.get('admin'):
        return redirect('admin')
    data = show.objects.all()
    return render(request, "showtime.html", {'data': data})


def edit_time(request,show_id):
    if request.method=="POST":
        is_available = request.POST.get("is_available") == "on"
        
        show.objects.filter(show_id=show_id).update(is_available=is_available)
        return redirect("showtime")
    else:
       
        data = show.objects.filter(show_id=show_id).first()
        return render(request, "edit_time.html", {'data': data})
def send_whatsapp_message(request):
    url = f"https://graph.facebook.com/v18.0/{settings.WHATSAPP_PHONE_NUMBER_ID}/messages"
    token = settings.WHATSAPP_ACCESS_TOKEN
    to_number = "919876543210"

    payload = {
        "messaging_product": "whatsapp",
        "to": to_number,
        "text": {"body": "Test message from WhatsApp Cloud API!"}
    }

    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    response = requests.post(url, json=payload, headers=headers)
    return JsonResponse(response.json())
def booking_details(request):
    # Check if user is logged in
    user_id = request.session.get('userid')
    if not user_id:
        return redirect('login')  # redirect to login page if not logged in

    # Get all bookings made by this user
    user_bookings = Booking.objects.filter(user=user_id).order_by('-show_date')

    # Prepare data including movie, items, and feedback
    booking_data = []
    for booking in user_bookings:
        booking_items = BookingItem.objects.filter(booking=booking)
        first_item = booking_items.first()
        movie = first_item.set_price.m_id if first_item else None

        # Attach feedback for this user, movie, and booking
        feedback = None
        if movie:
            feedback = Feedback.objects.filter(
                user_id=user_id,
                movie=movie,
                booking=booking
            ).first()

        booking_data.append({
            'booking': booking,
            'movie': movie,
            'booking_items': booking_items,
            'feedback': feedback,  # pass feedback object
        })

    context = {
        'booking_data': booking_data,
    }
    return render(request, 'booking_details.html', context)
def submit_feedback(request):
    if request.method == "POST":
        user_id = request.POST.get("user_id")
        movie_id = request.POST.get("movie_id")
        booking_id = request.POST.get("booking_id")
        rating = request.POST.get("rating")

        user = User.objects.get(pk=user_id)
        movie = Movie.objects.get(pk=movie_id)
        booking = Booking.objects.get(pk=booking_id)

        # Check if feedback already exists
        if Feedback.objects.filter(user=user, movie=movie, booking=booking).exists():
            return JsonResponse({"status": "error", "message": "Feedback already submitted."})

        Feedback.objects.create(user=user, movie=movie, booking=booking, rating=rating)
        return JsonResponse({"status": "success"})
    return JsonResponse({"status": "error", "message": "Invalid request."})

import io, os
from PIL import Image, ImageDraw, ImageFont
import qrcode
from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from .models import Booking

def download_ticket(request, booking_id):
    # --- Fetch booking details ---
    booking = get_object_or_404(Booking, id=booking_id)
    first_item = booking.items.first()
    if not first_item:
        return HttpResponse("No booking items found.", status=400)

    movie = first_item.set_price.m_id
    seats = ", ".join([item.seat_no for item in booking.items.all()])
    screen_no = getattr(first_item.set_price, "screen_no", "3")
    time_text = getattr(booking, "show_time", "7:30 PM")

    # --- Canvas setup ---
    width, height = 950, 420
    ticket_bg = (255, 249, 230)
    header_color = (90, 45, 120)
    footer_color = (90, 45, 120)
    text_color = (40, 30, 30)

    # Outer white background
    outer = Image.new("RGBA", (width + 80, height + 80), (255, 255, 255, 255))
    ticket = Image.new("RGBA", (width, height), ticket_bg)
    draw = ImageDraw.Draw(ticket)

    # --- Cutout sides ---
    mask = Image.new("L", (width, height), 255)
    mdraw = ImageDraw.Draw(mask)
    notch_r = 38
    for y in [110, 310]:
        mdraw.ellipse((-notch_r, y - notch_r, notch_r, y + notch_r), fill=0)
import io, os
from PIL import Image, ImageDraw, ImageFont
import qrcode
from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from .models import Booking

def download_ticket(request, booking_id):
    # --- Fetch booking details ---
    booking = get_object_or_404(Booking, id=booking_id)
    first_item = booking.items.first()
    if not first_item:
        return HttpResponse("No booking items found.", status=400)

    movie = first_item.set_price.m_id
    seats = ", ".join([item.seat_no for item in booking.items.all()])
    screen_no = getattr(first_item.set_price, "screen_no", "3")
    time_text = getattr(booking, "show_time", "7:30 PM")

    # --- Canvas setup ---
    width, height = 950, 420
    ticket_bg = (255, 249, 230)  # ticket background
    header_color = (90, 45, 120)  # purple header
    footer_color = (90, 45, 120)  # purple footer
    text_color = (40, 30, 30)     # all text color

    # Outer white background
    outer = Image.new("RGBA", (width + 80, height + 80), (255, 255, 255, 255))
    ticket = Image.new("RGBA", (width, height), ticket_bg)
    draw = ImageDraw.Draw(ticket)

    # --- Cutout sides ---
    mask = Image.new("L", (width, height), 255)
    mdraw = ImageDraw.Draw(mask)
    notch_r = 38
    for y in [110, 310]:
        mdraw.ellipse((-notch_r, y - notch_r, notch_r, y + notch_r), fill=0)
        mdraw.ellipse((width - notch_r, y - notch_r, width + notch_r, y + notch_r), fill=0)
    ticket.putalpha(mask)

    # --- Header and Footer Rectangles ---
    draw.rectangle([(0, 0), (width, 90)], fill=header_color)
    draw.rectangle([(0, height - 45), (width, height)], fill=footer_color)

    # --- Fonts ---
    font_header = ImageFont.truetype(os.path.join(settings.BASE_DIR, "arialbd.ttf"), 56)
    font_details = ImageFont.truetype(os.path.join(settings.BASE_DIR, "arial.ttf"), 28)

    # --- Header Text ---
    draw.text((width//2 - 160, 18), "MOVIE TICKET", fill="white", font=font_header)

    # --- Logos ---
    left_logo_path = os.path.join(settings.BASE_DIR, "static", "images", "clapboard.png")
    right_logo_path = os.path.join(settings.BASE_DIR, "static", "images", "camera.png")
    try:
        left_logo = Image.open(left_logo_path).convert("RGBA").resize((50, 50))
        right_logo = Image.open(right_logo_path).convert("RGBA").resize((50, 50))
        ticket.paste(left_logo, (70, 20), left_logo)
        ticket.paste(right_logo, (width - 120, 20), right_logo)
    except Exception as e:
        print(f"⚠️ Logo not found: {e}")

    # --- Movie Details (all same font and size) ---
    start_x, start_y = 80, 130
    spacing = 50
    details = [
        ("Movie:", movie.name),
        ("Screen:", f"Screen {screen_no}"),
        ("Seat:", seats),
        ("Date:", str(booking.show_date)),
        ("Time:", str(time_text)),
        ("Total:", f"₹{booking.total_amount}")
    ]

    for i, (label, value) in enumerate(details):
        y = start_y + i * spacing
        draw.text((start_x, y), label, fill=text_color, font=font_details)
        draw.text((start_x + 150, y), value, fill=text_color, font=font_details)  # same font & color

 
    qr_text = (
        f"🎬 Movie: {movie.name}\n"
        f"🎟️ Booking ID: {booking.id}\n"
        f"📅 Date: {booking.show_date}\n"
        f"🕒 Time: {time_text}\n"
        f"💺 Seats: {seats}\n"
        f"💰 Total: ₹{booking.total_amount}"
    )
    qr = qrcode.make(qr_text)
    qr = qr.resize((150, 150))
    ticket.paste(qr, (700, 160))

    # --- Divider ---
    for y in range(100, height - 80, 15):
        draw.line([(640, y), (640, y + 5)], fill=(100, 80, 80), width=2)

    # --- Booking ID at bottom ---
    text_w, _ = draw.textsize(f"Booking ID: {booking.id}", font=font_details)
    draw.text((width - text_w - 50, height - 38),
              f"Booking ID: {booking.id}",
              fill="white", font=font_details)

    # --- Merge ticket on white background ---
    outer.paste(ticket, (40, 40), ticket)

    # --- Save to memory ---
    buffer = io.BytesIO()
    outer.save(buffer, format="PNG")
    buffer.seek(0)

    # --- Return as downloadable file ---
    response = HttpResponse(buffer, content_type="image/png")
    response["Content-Disposition"] = f'attachment; filename="ticket_{booking.id}.png"'
    return response
from django.http import HttpResponse
from django.shortcuts import redirect
from django.views.decorators.csrf import csrf_exempt
from django.utils.timezone import now
from twilio.twiml.messaging_response import MessagingResponse
from .models import Movie, Feedback

@csrf_exempt
def wbook(request):
    session = request.session
    today = now().date()

    if request.method == "POST":
        incoming_msg = request.POST.get("Body", "").strip().lower()
        response = MessagingResponse()
        reply = response.message()

        # ----------- Handle exit ----------
        if incoming_msg == "exit":
            for key in list(session.keys()):
                session.pop(key, None)
            session.modified = True
            reply.body("🔄 Restarting...\n\n📘 Do you want to know about movies?\n1️⃣ Yes\n2️⃣ No")
            return HttpResponse(str(response), content_type="application/xml")

        # ----------- Step 1: Ask if user wants movies ----------
        if session.get("step") is None:
            session["step"] = "ask_movies"
            session.modified = True
            reply.body("📘 Do you want to know about movies?\n1️⃣ Yes\n2️⃣ No")
            return HttpResponse(str(response), content_type="application/xml")

        # ----------- Step 2: User chooses Yes/No ----------
        elif session.get("step") == "ask_movies":
            if incoming_msg == "1":
                movies = Movie.objects.filter(is_active=True)
                if not movies.exists():
                    reply.body("🎞️ No movies available.\nType 'exit' to restart.")
                    return HttpResponse(str(response), content_type="application/xml")

                # Save movie mapping in session
                session["movies"] = {str(i+1): m.id for i, m in enumerate(movies)}
                session["step"] = "show_movies"
                session.modified = True

                msg = "🎬 *Available Movies:*\n"
                for i, m in enumerate(movies, 1):
                    msg += f"{i}. {m.name} (Release: {m.release_date})\n"
                msg += "\nReply with movie number (or multiple numbers separated by commas) to see:\n1️⃣ Movie Details\n2️⃣ Feedbacks\nType 'exit' to restart."
                reply.body(msg)
                return HttpResponse(str(response), content_type="application/xml")

            elif incoming_msg == "2":
                reply.body("👋 Okay! Type 'exit' to start again.")
                for key in list(session.keys()):
                    session.pop(key, None)
                session.modified = True
                return HttpResponse(str(response), content_type="application/xml")

            else:
                reply.body("⚠️ Invalid choice. Reply with 1️⃣ or 2️⃣.\nOr type 'exit' to restart.")
                return HttpResponse(str(response), content_type="application/xml")

        # ----------- Step 3: Show movie details or feedback ----------
        elif session.get("step") == "show_movies":
            selected_numbers = [n.strip() for n in incoming_msg.split(",") if n.strip().isdigit()]
            movies_dict = session.get("movies", {})

            if not selected_numbers:
                reply.body("⚠️ Invalid input. Reply with movie number(s) separated by commas or type 'exit'.")
                return HttpResponse(str(response), content_type="application/xml")

            msg = ""
            for num in selected_numbers:
                movie_id = movies_dict.get(num)
                if not movie_id:
                    msg += f"⚠️ Movie {num} not found.\n"
                    continue
                movie = Movie.objects.get(id=movie_id)
                # Display movie details
                msg += f"\n🎬 *{movie.name}*\nRelease: {movie.release_date}\nLanguage: {movie.language}\nDescription: {movie.description or 'N/A'}\n"

                # Display feedbacks
                feedbacks = Feedback.objects.filter(movie=movie)
                if feedbacks.exists():
                    msg += "⭐ Feedbacks:\n"
                    for fb in feedbacks:
                        rating_stars = "★" * fb.rating + "☆" * (5 - fb.rating)
                        msg += f"{fb.user.user_name if fb.user else 'Anonymous'}: {rating_stars}\n"
                else:
                    msg += "⭐ No feedbacks yet.\n"

            msg += "\nType 'exit' to restart."
            reply.body(msg)
            return HttpResponse(str(response), content_type="application/xml")

    # ----------- GET request: initial message ----------
    response = MessagingResponse()
    response.message("📘 Do you want to know about movies?\n1️⃣ Yes\n2️⃣ No")
    return HttpResponse(str(response), content_type="application/xml")

from django.shortcuts import render, redirect
from django.db import transaction
from django.utils.timezone import now, localtime
from datetime import date, timedelta
from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from .models import Movie, show, screen, Seats, SetPrice, Booking, BookingItem, User

import json


def seat_selection(request):
    if request.method == "POST":
        selected_date   = request.POST.get("selected_date")
        selected_screen = request.POST.get("selected_screen")
        selected_slot   = request.POST.get("selected_slot")
        selected_movie  = request.POST.get("selected_movie")

        start_time_obj = None
        if selected_slot:
            try:
                start_time_str = selected_slot.split(' - ')[0].strip()
                start_time_obj = show.objects.filter(start_time=start_time_str).first()
            except Exception:
                start_time_obj = None

        show_obj  = show.objects.filter(start_time=start_time_str).first() if start_time_obj else None
        movie_obj = Movie.objects.filter(name=selected_movie).first() if selected_movie else None

        # Build seat map grouped per 10 (Front/Middle/Balcony)
        all_columns = {}
        seat_types = ["Front", "Middle", "Balcony"]
        for s_type in seat_types:
            seats_qs = screen.objects.filter(s_name=selected_screen, seat_type=s_type)
            seat_list = list(seats_qs.values("seat_no", "seat_type"))
            chunk_size = 10
            grouped = [seat_list[i:i+chunk_size] for i in range(0, len(seat_list), chunk_size)]
            all_columns[s_type] = grouped

        # Prices per seat type
        prices = {"Front": 0, "Middle": 0, "Balcony": 0}
        set_prices = []
        if show_obj and movie_obj and selected_screen:
            seat_type_objs = {s.s_name: s for s in Seats.objects.filter(s_name__in=seat_types)}
            for s_type in seat_types:
                sp = SetPrice.objects.filter(show_id=show_obj, s_name=selected_screen,
                                             m_id=movie_obj, s_id=seat_type_objs.get(s_type)).first()
                if sp:
                    set_prices.append(sp)
                    prices[s_type] = sp.price

        # Compute booked seats
        booked_seats = set()
        if selected_date and set_prices:
            booked_seats = set(
                BookingItem.objects.filter(booking__show_date=selected_date,
                                           booking__status="CONFIRMED",
                                           set_price__in=set_prices)
                .values_list("seat_no", flat=True)
            )

        # Mark sold
        for s_type, columns in all_columns.items():
            for col in columns:
                for seat in col:
                    seat["is_sold"] = seat["seat_no"] in booked_seats if booked_seats else False

        return render(request, "seat_sel.html", {
            "selected_date": selected_date,
            "selected_screen": selected_screen,
            "selected_slot": selected_slot,
            "selected_movie": selected_movie,
            "all_columns": all_columns,
            "prices": prices,
            "RAZORPAY_KEY_ID": settings.RAZORPAY_KEY_ID
        })

    return render(request, "seat_sel.html", {"prices": {"Front": 0, "Middle": 0, "Balcony": 0}})


# ---------------- Create Razorpay Order ----------------
@csrf_exempt
def create_order(request):
    if request.method == "POST":
        data = json.loads(request.body)
        amount = int(data.get("total_price", 0)) * 100  # in paise

        import razorpay
        client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))
        order = client.order.create({"amount": amount, "currency": "INR", "payment_capture": 1})

        return JsonResponse(order)
    return JsonResponse({"error": "Invalid request"}, status=400)


# ---------------- Confirm Booking After Payment ----------------
def confirm_booking(request):
    if request.method != "POST":
        return redirect("seat_selection")

    if not request.session.get("userid"):
        return redirect("login")

    user = User.objects.filter(user_id=request.session["userid"]).first()
    if not user:
        return redirect("login")

    selected_movie  = request.POST.get("selected_movie")
    selected_date   = request.POST.get("selected_date")
    selected_slot   = request.POST.get("selected_slot")
    selected_screen = request.POST.get("selected_screen")
    seats_csv       = request.POST.get("selected_seats", "")
    seat_list = [s.strip() for s in seats_csv.split(",") if s.strip()]

    mv = Movie.objects.filter(name=selected_movie).first()
    try:
        start_time = selected_slot.split(" - ")[0].strip()
    except:
        start_time = None
    sh = show.objects.filter(start_time=start_time).first()
    sdate = selected_date

    seat_info = {s.seat_no: s.seat_type for s in screen.objects.filter(s_name=selected_screen)}

    sp_qs = SetPrice.objects.filter(m_id=mv, s_name=selected_screen, show_id=sh, available=True)
    sp_by_type = {p.s_id.s_name: p for p in sp_qs}

    items_payload = []
    total = 0
    for sn in seat_list:
        st = seat_info.get(sn)
        if not st:
            return render(request, "seat_sel.html", {"error": f"Invalid seat: {sn}"})
        sp = sp_by_type.get(st)
        if not sp:
            return render(request, "seat_sel.html", {"error": f"No price configured for seat type: {st}"})
        total += sp.price
        items_payload.append((sn, sp))

    existing = BookingItem.objects.filter(booking__show_date=sdate, booking__status="CONFIRMED",
                                          set_price__in=sp_qs, seat_no__in=seat_list).values_list("seat_no", flat=True)
    taken = set(existing)
    if taken:
        return render(request, "seat_sel.html", {"error": f"Seats already booked: {', '.join(sorted(taken))}"})

    with transaction.atomic():
        booking = Booking.objects.create(user=user, show_date=sdate, total_amount=total, status="CONFIRMED")
        BookingItem.objects.bulk_create([
            BookingItem(booking=booking, set_price=sp, seat_no=sn, price=sp.price)
            for (sn, sp) in items_payload
        ])

    return redirect("booking_details")






# from django.shortcuts import redirect
# from django.views.decorators.csrf import csrf_exempt
# from django.conf import settings
# from django.db import transaction
# from django.utils.timezone import now, localtime
# from django.db.models import Q
# from django.http import HttpResponse
# from twilio.rest import Client
# from twilio.twiml.messaging_response import MessagingResponse
# from datetime import timedelta
# from .models import User, Movie, show, screen, SetPrice, Booking, BookingItem

# @csrf_exempt
# def wbook(request):
#     """
#     WhatsApp Movie Booking Flow with seat selection.
#     Booking is confirmed immediately after selecting seats.
#     """

#     today = now().date()
#     current_time = localtime(now()).time()
#     session = request.session

#     # ---------------- POST REQUEST ----------------
#     if request.method == 'POST':
#         incoming_msg = request.POST.get('Body', '').strip()
#         response = MessagingResponse()
#         reply = response.message()

#         # ---------- Handle exit ----------
#         if incoming_msg.lower() == "exit":
#             for key in ['step','movies','selected_movie','chosen_date','slots',
#                         'selected_slot','price_map','selected_price','quantity',
#                         'available_seats','chosen_seats','total_price']:
#                 session.pop(key, None)
#             session.modified = True
#             reply.body("❌ Booking cancelled. To start again, reply 1 to see available movies.")
#             return HttpResponse(str(response), content_type='application/xml')

#         # -------- Step 1: Show movies --------
#         if session.get('step') is None:
#             if incoming_msg == "1":
#                 valid_prices = SetPrice.objects.filter(
#                     Q(end_date__isnull=True) | Q(end_date__gte=today)
#                 )
#                 movies = Movie.objects.filter(
#                     id__in=valid_prices.values_list('m_id', flat=True),
#                     is_active=True
#                 ).distinct()
#                 if not movies.exists():
#                     reply.body("🎞️ No movies available right now.")
#                     return HttpResponse(str(response), content_type='application/xml')

#                 session['movies'] = {str(i+1): m.id for i, m in enumerate(movies)}
#                 session['step'] = 'select_movie'
#                 session.modified = True

#                 msg = "🎬 Available Movies:\n"
#                 for i, m in enumerate(movies, 1):
#                     msg += f"{i}. {m.name}\n"
#                 msg += "\nReply with the number of the movie you want to book or 'exit' to cancel."
#                 reply.body(msg)
#             elif incoming_msg == "2":
#                 reply.body("👋 Thank you! Have a great day!")
#             else:
#                 reply.body("⚠️ Please reply 1 to see movies or 2 to exit.")
#             return HttpResponse(str(response), content_type='application/xml')

#         # -------- Step 2: Select movie --------
#         elif session.get('step') == 'select_movie':
#             movies_dict = session.get('movies', {})
#             selected_id = movies_dict.get(incoming_msg)
#             if not selected_id:
#                 reply.body("⚠️ Invalid movie number. Reply with a valid number or 'exit'.")
#                 return HttpResponse(str(response), content_type='application/xml')

#             movie = Movie.objects.get(id=selected_id)
#             session['selected_movie'] = movie.id
#             session['step'] = 'select_date'
#             session.modified = True

#             msg = f"🎞️ You selected *{movie.name}*.\n📅 Choose your date:\n"
#             msg += f"1️⃣ Today ({today})\n2️⃣ Tomorrow ({today + timedelta(days=1)})\n"
#             msg += f"3️⃣ Day after tomorrow ({today + timedelta(days=2)})"
#             reply.body(msg)
#             return HttpResponse(str(response), content_type='application/xml')

#         # -------- Step 3: Select date --------
#         elif session.get('step') == 'select_date':
#             date_options = {"1": today, "2": today + timedelta(days=1), "3": today + timedelta(days=2)}
#             chosen_date = date_options.get(incoming_msg)
#             if not chosen_date:
#                 reply.body("⚠️ Invalid choice. Reply 1, 2, 3 or 'exit'.")
#                 return HttpResponse(str(response), content_type='application/xml')

#             movie_id = session.get('selected_movie')
#             movie = Movie.objects.get(id=movie_id)
#             qs = SetPrice.objects.filter(m_id=movie, available=True, show_id__is_available=True)
#             if chosen_date == today:
#                 qs = qs.filter(show_id__start_time__gt=current_time)

#             slots = qs.values("show_id_id", "show_id__start_time", "show_id__end_time").distinct().order_by("show_id__start_time")
#             if not slots:
#                 reply.body("⚠️ No available slots for that date. Reply 'exit' to cancel.")
#                 return HttpResponse(str(response), content_type='application/xml')

#             session['chosen_date'] = str(chosen_date)
#             session['slots'] = {str(i+1): s["show_id_id"] for i, s in enumerate(slots)}
#             session['step'] = 'select_slot'
#             session.modified = True

#             msg = f"🎬 Available showtimes for {movie.name} on {chosen_date}:\n"
#             for i, s in enumerate(slots, 1):
#                 msg += f"{i}. {s['show_id__start_time'].strftime('%H:%M')} - {s['show_id__end_time'].strftime('%H:%M')}\n"
#             msg += "\nReply with the number of the slot or 'exit' to cancel."
#             reply.body(msg)
#             return HttpResponse(str(response), content_type='application/xml')

#         # -------- Step 4: Select slot --------
#         elif session.get('step') == 'select_slot':
#             slots_dict = session.get('slots', {})
#             slot_id = slots_dict.get(incoming_msg)
#             if not slot_id:
#                 reply.body("⚠️ Invalid slot number. Reply with a valid number or 'exit'.")
#                 return HttpResponse(str(response), content_type='application/xml')

#             session['selected_slot'] = slot_id
#             session['step'] = 'select_ticket_type'
#             session.modified = True

#             movie_id = session.get('selected_movie')
#             movie = Movie.objects.get(id=movie_id)
#             show_prices = SetPrice.objects.filter(show_id_id=slot_id, m_id=movie, available=True)

#             msg = "🎟️ Available Ticket Types:\n"
#             session['price_map'] = {}
#             for i, p in enumerate(show_prices, 1):
#                 msg += f"{i}. {p.s_name} - ₹{p.price}\n"
#                 session['price_map'][str(i)] = {'price_id': p.p_id, 'price': p.price, 's_name': p.s_name, 'screen': p.s_name}
#             msg += "\nReply with the number of the ticket type or 'exit' to cancel."
#             reply.body(msg)
#             return HttpResponse(str(response), content_type='application/xml')

#         # -------- Step 5: Select ticket type --------
#         elif session.get('step') == 'select_ticket_type':
#             price_map = session.get('price_map', {})
#             selected_type = price_map.get(incoming_msg)
#             if not selected_type:
#                 reply.body("⚠️ Invalid ticket type number. Reply with a valid number or 'exit'.")
#                 return HttpResponse(str(response), content_type='application/xml')

#             session['selected_price'] = selected_type
#             session['step'] = 'select_quantity'
#             session.modified = True
#             reply.body("🎫 How many tickets do you want to book? Or type 'exit' to cancel.")
#             return HttpResponse(str(response), content_type='application/xml')

#         # -------- Step 6: Select quantity and seats --------
#         elif session.get('step') == 'select_quantity':
#             if not incoming_msg.isdigit() or int(incoming_msg) <= 0:
#                 reply.body("⚠️ Please enter a valid number of tickets or 'exit'.")
#                 return HttpResponse(str(response), content_type='application/xml')

#             quantity = int(incoming_msg)
#             session['quantity'] = quantity
#             session['step'] = 'select_seats'
#             session.modified = True

#             price_data = session.get('selected_price')
#             screen_name = price_data.get('screen')

#             # Get all seats for this screen & type
#             seat_qs = screen.objects.filter(s_name=screen_name, seat_type=price_data.get('s_name'), is_available=True).order_by("seat_no")
#             all_seats = [s.seat_no for s in seat_qs]

#             # Get already booked seats
#             booked_seats = set(
#                 BookingItem.objects.filter(
#                     booking__show_date=session.get('chosen_date'),
#                     booking__status="CONFIRMED",
#                     set_price_id=price_data['price_id']
#                 ).values_list('seat_no', flat=True)
#             )

#             available_seats = [s for s in all_seats if s not in booked_seats]
#             session['available_seats'] = available_seats

#             if len(available_seats) < quantity:
#                 reply.body(f"⚠️ Only {len(available_seats)} seats are available. Reduce quantity or choose another type.")
#                 return HttpResponse(str(response), content_type='application/xml')

#             msg = f"🎫 You want to book {quantity} ticket(s).\nAvailable seats:\n"
#             msg += ", ".join(available_seats) + "\n"
#             msg += f"Reply with seat numbers separated by commas (e.g., {','.join(available_seats[:quantity])}) or 'exit'."
#             reply.body(msg)
#             return HttpResponse(str(response), content_type='application/xml')

#         # -------- Step 7: Select seats and confirm booking --------
#         elif session.get('step') == 'select_seats':
#             chosen_seats = [s.strip() for s in incoming_msg.split(',')]
#             available_seats = session.get('available_seats', [])
#             quantity = session.get('quantity')

#             if len(chosen_seats) != quantity:
#                 reply.body(f"⚠️ Please select exactly {quantity} seats or type 'exit'.")
#                 return HttpResponse(str(response), content_type='application/xml')

#             for s in chosen_seats:
#                 if s not in available_seats:
#                     reply.body(f"⚠️ Seat {s} is not available. Choose from: {', '.join(available_seats)} or 'exit'.")
#                     return HttpResponse(str(response), content_type='application/xml')

#             session['chosen_seats'] = chosen_seats
#             total = session.get('selected_price')['price'] * quantity
#             session['total_price'] = total

#             # -------- Save booking immediately --------
#             user_id = session.get("userid")
#             user = User.objects.get(user_id=user_id)
#             price_data = session.get('selected_price')
#             chosen_date = session.get('chosen_date')

#             with transaction.atomic():
#                 booking = Booking.objects.create(
#                     user=user,
#                     show_date=chosen_date,
#                     total_amount=total,
#                     status="CONFIRMED"
#                 )
#                 BookingItem.objects.bulk_create([
#                     BookingItem(
#                         booking=booking,
#                         set_price_id=price_data['price_id'],
#                         seat_no=seat,
#                         price=price_data['price']
#                     ) for seat in chosen_seats
#                 ])

#             reply.body(f"✅ Booking confirmed for '{Movie.objects.get(id=session.get('selected_movie')).name}' on {chosen_date}.\nSeats: {', '.join(chosen_seats)}\nEnjoy your movie! 🍿")

#             # Clear session
#             for key in ['step','movies','selected_movie','chosen_date','slots',
#                         'selected_slot','price_map','selected_price','quantity',
#                         'available_seats','chosen_seats','total_price']:
#                 session.pop(key, None)
#             session.modified = True

#             return HttpResponse(str(response), content_type='application/xml')

#     # ---------------- GET REQUEST ----------------
#     if not session.get("userid"):
#         return redirect('login')

#     try:
#         user = User.objects.get(user_id=session.get("userid"))
#         initial_message = f"🎬 Hello, {user.user_name}! Do you want to book a movie ticket?\n1️⃣ Yes\n2️⃣ No"
#         client = Client(settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN)
#         message = client.messages.create(
#             from_=settings.WHATSAPP_PHONE_NUMBER,
#             body=initial_message,
#             to=f"whatsapp:+91{user.user_mobile}"
#         )
#         return HttpResponse("✅ WhatsApp message sent! Check your WhatsApp.")

#     except User.DoesNotExist:
#         return redirect('login')
#     except Exception as e:
#         print("❌ Error:", e)
#         return HttpResponse("Something went wrong", status=500)
from django.shortcuts import get_object_or_404
from django.http import JsonResponse
from django.utils import timezone
from datetime import timedelta
from django.db.models import Q
from .models import User, Movie, SetPrice, Recommendation

def get_user_recommendations(request, user_id):
    """
    Return personalized movie recommendations for a user.
    Filters out expired/unavailable movies.
    Optionally includes similarity scores if stored.
    """
    user = get_object_or_404(User, user_id=user_id)
    rec = getattr(user, 'recommendations', None)  # OneToOne field link (User → Recommendation)

    if not rec or not rec.recommended_ids:
        return JsonResponse({
            'user': user.user_name,
            'recommendations': [],
            'message': "No recommendations available yet."
        })

    # Date filter: valid movies up to today + 3 days
    today = timezone.now().date()
    target_date = today + timedelta(days=3)

    # Only include movies that are available
    valid_movie_ids = list(
        SetPrice.objects.filter(
            Q(available=True, end_date__isnull=True) |
            Q(end_date__gte=target_date)
        ).values_list('m_id', flat=True).distinct()
    )

    # Filter recommendations by valid movies
    valid_recommendation_ids = [
        mid for mid in rec.recommended_ids if mid in valid_movie_ids
    ]

    if not valid_recommendation_ids:
        return JsonResponse({
            'user': user.user_name,
            'recommendations': [],
            'message': "All recommended movies are currently unavailable."
        })

    # Fetch movie details
    movies_qs = Movie.objects.filter(
        id__in=valid_recommendation_ids
    ).values('id', 'name', 'movie_image', 'release_date', 'language')

    id_to_movie = {m['id']: m for m in movies_qs}

    # Maintain order and include optional similarity if stored
    ordered_movies = []
    for mid in valid_recommendation_ids:
        movie = id_to_movie.get(mid)
        if movie:
            movie['similarity'] = getattr(rec, 'similarity_map', {}).get(str(mid), None)
            movie['movie_image'] = movie['movie_image'] or "/static/images/default.jpg"
            ordered_movies.append(movie)

    return JsonResponse({
        'user': user.user_name,
        'recommendations': ordered_movies,
        'count': len(ordered_movies)
    })


from django.shortcuts import render
from .models import Feedback

def feedback_details(request):
    feedbacks = Feedback.objects.select_related('user', 'movie', 'booking').all()
    return render(request, 'feedback_details.html', {'feedbacks': feedbacks})
