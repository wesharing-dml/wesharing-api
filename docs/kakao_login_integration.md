# Kakao Login Integration

## Endpoint

`POST /api/users/oauth/kakao`

```json
{
  "authorization_code": "Kakao redirect URI query parameter code",
  "redirect_uri": "https://app.example.com/auth/kakao/callback"
}
```

- `redirect_uri` may be omitted only when the client used `KAKAO_OAUTH_REDIRECT_URI`.
- When present, it must exactly match `KAKAO_OAUTH_REDIRECT_URI`; the server rejects a different URI.
- The endpoint exchanges the code with Kakao, gets the Kakao account ID, and issues the existing DML JWT tokens. Kakao provider tokens are never stored or returned.
- Kakao Developers must enable and require the `account_email` consent item. A login without a verified email returns `KAKAO_EMAIL_REQUIRED`.

## Account and DID behavior

- A Kakao account is linked by its immutable Kakao account ID.
- On first login, a user is created with `USER_INFO_PENDING`; the existing profile completion API remains responsible for activating the account and issuing the DID signup proof.
- If a non-deleted DML user with the same verified email already exists, the Kakao account ID is linked to that user. A Kakao account cannot be linked to multiple DML users.
- For `ACTIVE` users, the existing DID signup proof validation runs before JWT issuance, with the same timeout policy as email-code login.

## Required environment variables

```dotenv
KAKAO_OAUTH_REST_API_KEY=
KAKAO_OAUTH_CLIENT_SECRET=
KAKAO_OAUTH_REDIRECT_URI=
KAKAO_OAUTH_TIMEOUT_SEC=10
```

`KAKAO_OAUTH_CLIENT_SECRET` is optional unless it is enabled in Kakao Developers. The token and user-info URLs default to Kakao production endpoints and can be overridden only for controlled tests:

```dotenv
KAKAO_OAUTH_TOKEN_URL=https://kauth.kakao.com/oauth/token
KAKAO_OAUTH_USER_INFO_URL=https://kapi.kakao.com/v2/user/me
```

Profile-specific settings follow the existing convention, for example `DEV_KAKAO_OAUTH_REST_API_KEY` and `STAGE_KAKAO_OAUTH_REDIRECT_URI` with `ENV_PROFILE=dev` or `stage`.
