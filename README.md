# Online Cinema API

Backend for an online cinema on FastAPI: accounts with email activation and JWT, a movie
catalog managed by moderators, reactions, ratings, favorites and threaded comments.
Portfolio project for Mate Academy. Chosen functions: authentication and authorization,
movies, Docker, Poetry, Swagger, tests.

## Features

* Registration with an activation link valid for 24 hours, resending the link, login with
  JWT (access token for 5 minutes, refresh token for 7 days, stored in the database), logout,
  password change and password reset by email
* Celery beat deletes expired activation and password reset tokens every day at 08:00 Kyiv time
* User groups `user`, `moderator` and `admin`: moderators and admins manage movies, genres,
  stars and directors, admins change user groups and activate accounts manually
* Movie catalog with pagination, filters, sorting and search by title, description, actor
  and director; genres with movie counts
* Likes and dislikes, ratings from 1 to 10 with the average rating in the movie card,
  favorites with the same filters as the catalog
* Comments with replies of any depth, comment likes, and an email to the author when
  someone replies to a comment or likes it
* Swagger and ReDoc behind a login and password from `.env`

## Tech stack

Python 3.12, FastAPI, SQLAlchemy 2 (async), Alembic, PostgreSQL 18, Pydantic 2, PyJWT,
pwdlib (Argon2), Celery, Redis, MailHog, Docker Compose, Poetry, pytest

## Running with Docker

```shell
git clone https://github.com/rinotokun/online-cinema-project.git
cd online-cinema-project
cp .env.sample .env
```

Fill in the values in `.env`, then start the project:

```shell
docker compose up --build
```

The `migrator` service applies the migrations and loads the seed catalog (21 movies).
The API is available at `http://127.0.0.1:8000/`, emails arrive in MailHog at
`http://127.0.0.1:8025/`.

## Environment variables

| Variable | Description |
|---|---|
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Database name and credentials |
| `POSTGRES_HOST`, `POSTGRES_DB_PORT` | Database host and port |
| `EMAIL_HOST`, `EMAIL_PORT` | SMTP server, MailHog in development |
| `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS` | SMTP credentials and TLS |
| `SECRET_KEY_ACCESS`, `SECRET_KEY_REFRESH` | Keys for signing access and refresh tokens |
| `JWT_SIGNING_ALGORITHM` | JWT algorithm, `HS256` |
| `CELERY_BROKER_URL` | Redis URL for Celery |
| `DOCS_USERNAME`, `DOCS_PASSWORD` | Login and password for Swagger and ReDoc |

## Getting access

1. Register: `POST /api/v1/accounts/register/` with `email` and `password`
2. Open the activation email in MailHog and send the `email` and `token` from its link to
   `POST /api/v1/accounts/activate/`
3. Log in: `POST /api/v1/accounts/login/` returns `access_token` and `refresh_token`
4. Open `http://127.0.0.1:8000/docs`, sign in with `DOCS_USERNAME` and `DOCS_PASSWORD`
   from `.env`, press **Authorize** and paste the access token

No admin exists after the first start. To make your account an admin:

```shell
docker compose exec db psql -U <POSTGRES_USER> -d <POSTGRES_DB> -c "UPDATE users SET group_id = (SELECT id FROM user_groups WHERE name = 'admin') WHERE email = '<your email>';"
```

After that the admin gives other users the `moderator` or `admin` group through
`PATCH /api/v1/admin/users/{user_id}/group/`.

## Database structure

![Database structure](docs/db_diagram.drawio.png)

## Endpoints

Endpoints that need the access token have a lock in Swagger, which also shows parameters,
request bodies and response examples.

| Endpoint | Methods | Description |
|---|---|---|
| `/api/v1/accounts/register/` | POST | Register |
| `/api/v1/accounts/activate/` | POST | Activate the account with the emailed token |
| `/api/v1/accounts/resend-activation/request/` | POST | Get a new activation link |
| `/api/v1/accounts/login/` | POST | Get access and refresh tokens |
| `/api/v1/accounts/refresh/` | POST | Get a new access token |
| `/api/v1/accounts/logout/` | POST | Delete the refresh token |
| `/api/v1/accounts/me/` | GET | Your id, email and group |
| `/api/v1/accounts/change-password/` | POST | Change the password |
| `/api/v1/accounts/password-reset/request/` | POST | Get a password reset link |
| `/api/v1/accounts/reset-password/complete/` | POST | Set a new password with the token |
| `/api/v1/admin/users/{user_id}/group/` | PATCH | Change a user's group, admins only |
| `/api/v1/admin/users/{user_id}/activate/` | POST | Activate an account, admins only |
| `/api/v1/cinema/movies/` | GET, POST | Catalog, adding is for moderators and admins |
| `/api/v1/cinema/movies/{movie_id}/` | GET, PATCH, DELETE | Movie with the average rating, editing and deleting is for moderators and admins |
| `/api/v1/cinema/genres/` | GET, POST | Genres with movie counts, adding is for moderators and admins |
| `/api/v1/cinema/stars/`, `/api/v1/cinema/directors/` | GET, POST | Stars and directors, adding is for moderators and admins |
| `/api/v1/cinema/genres/{genre_id}/`, `/api/v1/cinema/stars/{star_id}/`, `/api/v1/cinema/directors/{director_id}/` | PATCH, DELETE | Moderators and admins |
| `/api/v1/cinema/movies/{movie_id}/reaction/` | POST | Like or dislike, the same reaction again removes it |
| `/api/v1/cinema/movies/{movie_id}/rating/` | PUT, DELETE | Rating from 1 to 10 |
| `/api/v1/favorites/movies/` | GET | Your favorites, with the catalog parameters |
| `/api/v1/favorites/movies/{movie_id}/` | POST, DELETE | Add a movie to favorites or remove it |
| `/api/v1/cinema/movies/{movie_id}/comments/` | GET, POST | Top-level comments, newest first, the list is public |
| `/api/v1/cinema/movies/{movie_id}/comments/{comment_id}/replies/` | GET, POST | Direct replies, oldest first, the list is public |
| `/api/v1/cinema/movies/{movie_id}/comments/{comment_id}/like/` | POST | Like a comment or remove the like |

Catalog parameters:

| Parameter | Values | Example |
|---|---|---|
| `page`, `per_page` | Page from 1, 1 to 20 movies per page (10 by default) | `?page=2&per_page=5` |
| `year` | Release year | `?year=2010` |
| `minimum_imdb_rating` | From 0 to 10 | `?minimum_imdb_rating=8.5` |
| `genre_id` | Genre id from `/api/v1/cinema/genres/` | `?genre_id=3` |
| `search` | Text in the title, description, actor or director | `?search=nolan` |
| `sort` | `price`, `year`, `votes`, with `-` for descending; `-votes` by default | `?sort=-price` |

Each comment in a list has `total_replies`, the number of its direct replies. Replies of
any level are opened with the replies endpoint and the reply's id.

## Adding a movie

`POST /api/v1/cinema/movies/` (moderators and admins), ids come from the genre, star and
director lists and from the seed certifications:

```json
{
  "name": "Interstellar",
  "year": 2014,
  "time": 169,
  "imdb": 8.7,
  "votes": 2200000,
  "meta_score": 74,
  "gross": 188020017,
  "description": "Explorers travel through a wormhole to save humanity.",
  "price": "5.99",
  "certification_id": 2,
  "genres_ids": [1, 4],
  "directors_ids": [1],
  "stars_ids": [3]
}
```

## Notes

* Movies cannot be bought in this project (cart, orders and payments are not among the
  chosen functions), so the rule "a purchased movie cannot be deleted" is not implemented.
* Certifications are a fixed list from the seed data and have no endpoints.
* "Popularity" in sorting is the number of IMDb votes (`votes`).
* The `user_profiles` table follows the specification, but there are no profile endpoints:
  avatar upload needs file storage, which is outside the chosen functions.

## Running tests

Tests use SQLite in memory and stub emails, so they run without Docker:

```shell
poetry install
poetry run pytest
poetry run flake8
```

339 tests, total coverage 88%.

![Test coverage](docs/coverage.png)
