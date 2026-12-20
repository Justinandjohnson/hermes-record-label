# Google Calendar connection

Hermes creates a dedicated secondary calendar per connected account, and uses the Google Calendar scope `https://www.googleapis.com/auth/calendar.app.created`. This scope allows Hermes to manage events on its own calendars, without granting access to the artist's other calendars.

## Connect on the computer running Hermes

1. Open Hermes Settings and find Google Calendar.
2. If the publisher has already configured an OAuth desktop client, choose **Connect Google and create calendar**. Otherwise, first provide a Google Desktop OAuth client JSON. See [Google's Desktop OAuth client setup](https://developers.google.com/workspace/calendar/api/quickstart/python#authorize_credentials_for_a_desktop_application).
3. Complete the Google consent flow in the system browser. Hermes uses the desktop loopback flow with a random local port and PKCE, and will create the `Hermes Record Label` calendar upon authorization.
4. Confirm the connection status in Settings. The calendar is separate from the primary calendar.

Disconnect removes Hermes's locally stored account authorization and attempts to revoke the Google grant. Existing calendar entries are preserved in the artist's Google account. To connect another account, disconnect first and sign in as that account.

## Publish for other artists

For a one-click sign-in experience, the publisher must own a Google Cloud project with Calendar API enabled, configure the OAuth consent screen for the intended audience, complete Google production publishing/verification as applicable, and provision a desktop OAuth client configuration for each supported platform. A distribution may set `CREDENTIALS_PATH` to its packaged client JSON. This is application identity, separate from each artist's account tokens. The current repository does not contain a publisher's OAuth client.

For private/developer installations, users may bring their own desktop client JSON instead. External apps in testing must register each authorized test user in Google Cloud. Follow [Google's desktop OAuth guidance](https://developers.google.com/identity/protocols/oauth2/native-app), [Calendar API scope guidance](https://developers.google.com/workspace/calendar/api/auth), and the Google Console's production consent-screen requirements.

Never distribute the generated `calendar-connection.json` file or other users' OAuth access and refresh tokens. They're written atomically under the current Hermes data directory's `google` folder; they are not included in the frontend or returned by the status API. A user-provided client JSON is stored in the same folder when no publisher path is configured.

Local calendar export remains available even when Google has not yet been authorized. Google calendar creation and synchronization require real consent and a valid OAuth client configuration.
