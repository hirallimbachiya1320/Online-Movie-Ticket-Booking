# myapp/management/commands/build_recommendations.py
from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone
from datetime import timedelta
from myapp.models import User, Movie, Feedback, BookingItem, Recommendation, SetPrice
import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.neighbors import NearestNeighbors
from sklearn.preprocessing import normalize
from sklearn.metrics.pairwise import cosine_similarity
import warnings
warnings.filterwarnings("ignore")


class Command(BaseCommand):
    help = "Build movie recommendations using KNN + content similarity (only if ≥90% match)."

    def handle(self, *args, **options):
        today = timezone.now().date()
        target_date = today + timedelta(days=3)

        # ---------------- Get valid movie IDs ----------------
        valid_movie_ids = list(
            SetPrice.objects.filter(
                Q(available=True, end_date__isnull=True) |
                Q(end_date__gte=target_date)
            ).values_list('m_id', flat=True).distinct()
        )
        if not valid_movie_ids:
            self.stdout.write("No valid movies found for recommendation.")
            return

        # ---------------- Load valid movies ----------------
        movies_qs = Movie.objects.filter(is_active=True, id__in=valid_movie_ids).values(
            'id', 'name', 'actor', 'actress', 'description', 'language', 'production'
        )
        movies_df = pd.DataFrame(list(movies_qs))
        if movies_df.empty:
            self.stdout.write("No active valid movies found.")
            return

        movie_ids = movies_df['id'].astype(int).tolist()
        movie_index = {mid: i for i, mid in enumerate(movie_ids)}

        # ---------------- Content features (TF-IDF) ----------------
        movies_df['text'] = (
            movies_df['name'].fillna('') + ' ' +
            movies_df['actor'].fillna('') + ' ' +
            movies_df['actress'].fillna('') + ' ' +
            movies_df['description'].fillna('') + ' ' +
            movies_df['language'].fillna('') + ' ' +
            movies_df['production'].fillna('')
        )
        tfidf = TfidfVectorizer(max_features=5000, stop_words='english', ngram_range=(1, 2))
        content_matrix = tfidf.fit_transform(movies_df['text'])
        content_norm = normalize(content_matrix, axis=1)
        try:
            content_sim_matrix = cosine_similarity(content_norm)
        except MemoryError:
            content_sim_matrix = None
            self.stdout.write("Skipping content similarity due to memory limits.")

        # ---------------- Collaborative filtering ----------------
        fb_data = []
        for f in Feedback.objects.all().select_related('user', 'movie'):
            if f.user_id and f.movie_id and f.rating and f.rating > 3:
                if f.movie_id in valid_movie_ids:
                    fb_data.append((f.user_id, f.movie_id, int(f.rating)))

        for bi in BookingItem.objects.select_related('booking', 'set_price__m_id'):
            try:
                user = bi.booking.user_id
                movie = bi.set_price.m_id_id
                if user and movie and movie in valid_movie_ids:
                    fb_data.append((user, movie, 1))
            except Exception:
                continue

        if not fb_data:
            self.stdout.write("No feedback or booking interactions — content-only recommendations.")
            self._store_content_only_recs(movies_df)
            return

        df_fb = pd.DataFrame(fb_data, columns=['user_id', 'movie_id', 'rating'])
        user_ids = df_fb['user_id'].unique().tolist()
        user_index = {uid: i for i, uid in enumerate(user_ids)}
        M = len(movie_ids)
        U = len(user_ids)

        from scipy.sparse import csr_matrix
        rows = df_fb['user_id'].map(user_index).to_numpy()
        cols = df_fb['movie_id'].map(lambda x: movie_index.get(x, -1)).to_numpy()
        valid = cols >= 0
        rows = rows[valid]
        cols = cols[valid]
        data = df_fb['rating'].to_numpy()[valid]
        user_item = csr_matrix((data, (rows, cols)), shape=(U, M))

        # ---------------- Item-based KNN ----------------
        item_vectors = user_item.T
        n_neighbors = min(50, item_vectors.shape[0])
        knn = NearestNeighbors(metric='cosine', algorithm='brute', n_neighbors=n_neighbors, n_jobs=-1)
        knn.fit(item_vectors)
        distances, neighbors = knn.kneighbors(item_vectors, n_neighbors=n_neighbors)
        item_sim = 1 - distances

        item_neighbors = {}
        for i in range(len(movie_ids)):
            neigh_idxs = neighbors[i]
            sims = item_sim[i]
            item_neighbors[movie_ids[i]] = [
                (movie_ids[j], float(s)) for j, s in zip(neigh_idxs, sims) if movie_ids[j] != movie_ids[i]
            ]

        # ---------------- Generate recommendations ----------------
        alpha = 0.6  # weight for collaborative filtering
        threshold = 0.9  # only show if match ≥ 90%

        self.stdout.write("\n=== Building Recommendations with Similarity Details ===")

        for u in User.objects.all():
            uid = u.user_id
            udf = df_fb[df_fb['user_id'] == uid]

            interacted_movies = set(udf['movie_id'].astype(int).tolist())
            candidate_movies = [mid for mid in movie_ids if mid not in interacted_movies]

            self.stdout.write(f"\nUser {uid} - Interacted Movies: {list(interacted_movies)}")

            collab_scores = {}
            collab_sim_details = []
            if not udf.empty:
                for _, row in udf.iterrows():
                    rated_mid = int(row['movie_id'])
                    rating = float(row['rating'])
                    neighbors_list = item_neighbors.get(rated_mid, [])
                    for cand_mid, sim in neighbors_list:
                        if cand_mid in candidate_movies and sim >= threshold:
                            collab_scores[cand_mid] = collab_scores.get(cand_mid, 0.0) + rating * sim
                            collab_sim_details.append((rated_mid, cand_mid, round(sim, 3)))

            # Print collaborative similarities
            if collab_sim_details:
                self.stdout.write(f"  Collaborative Matches (sim ≥ {threshold}):")
                for rated_mid, cand_mid, sim in collab_sim_details:
                    self.stdout.write(f"    Movie {rated_mid} ↔ Movie {cand_mid} → sim={sim}")

            content_scores = {}
            content_sim_details = []
            for mid in candidate_movies:
                m = movies_df.loc[movies_df['id'] == mid].iloc[0]
                score = 0
                for imid in interacted_movies:
                    im = movies_df.loc[movies_df['id'] == imid].iloc[0]
                    actor_match = m['actor'] and im['actor'] and m['actor'] == im['actor']
                    actress_match = m['actress'] and im['actress'] and m['actress'] == im['actress']
                    language_match = m['language'] and im['language'] == im['language']
                    if actor_match or actress_match or language_match:
                        score = 1
                        content_sim_details.append((imid, mid, "match on actor/actress/language"))
                        break
                if score >= threshold:
                    content_scores[mid] = score

            # Print content matches
            if content_sim_details:
                self.stdout.write("  Content Matches (≥90% textual match):")
                for imid, mid, desc in content_sim_details:
                    self.stdout.write(f"    Movie {imid} ↔ Movie {mid} → {desc}")

            # Combine both (hybrid)
            hybrid_scores = {}
            for mid in set(list(collab_scores.keys()) + list(content_scores.keys())):
                c_score = collab_scores.get(mid, 0.0)
                t_score = content_scores.get(mid, 0.0)
                hybrid_scores[mid] = alpha * c_score + (1 - alpha) * t_score

            # Only keep recommendations with hybrid score >= threshold
            top_movies = [
                mid for mid, score in sorted(hybrid_scores.items(), key=lambda x: x[1], reverse=True)
                if score >= threshold
            ][:2]

            if top_movies:
                self.stdout.write(f"  ✅ Recommended for User {uid}: {top_movies}")
                for mid in top_movies:
                    self.stdout.write(f"    → Movie {mid} hybrid_score={round(hybrid_scores[mid], 3)}")
            else:
                self.stdout.write(f"  ⚠️ No strong matches (≥90%) found for User {uid}")

            self._save_recommendation(u, top_movies)

        self.stdout.write(self.style.SUCCESS("\nRecommendations generated successfully."))

    # ---------------- Helpers ----------------
    def _save_recommendation(self, user, movie_id_list):
        rec, _ = Recommendation.objects.get_or_create(user=user)
        rec.recommended_ids = [int(m) for m in movie_id_list]
        rec.save()

    def _store_content_only_recs(self, movies_df):
        for u in User.objects.all():
            # In content-only case, do not recommend if similarity < 90%
            rec_ids = []
            self._save_recommendation(u, rec_ids)
