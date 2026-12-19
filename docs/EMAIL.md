# E-mail when a business registers itself

Mizan Platform can send AG Software an e-mail each time a business registers on the login page
(**New business? Register here**). It uses an ordinary mailbox of your hosting, so no mail server of
your own is needed. Sending runs in the background: a wrong or slow mail setting never stops a
registration; the result shows on the Settings page as *Last e-mail: Sent* or *Failed*.

## 1. Make the mailbox in cPanel

1. cPanel → **Email Accounts** → **+ Create**.
2. Username `noreply`, domain `appmizan.org`, a strong password. Create.
3. On that mailbox click **Connect Devices**. Note the **Secure SSL/TLS Settings**:
   outgoing server (usually `mail.appmizan.org`) and SMTP port (usually `465`).

## 2. Type the settings in Mizan Platform

Mizan Platform → **Settings** → **E-mail for new registrations**:

| Box | Type |
|---|---|
| Send me an e-mail for each new registration | tick |
| Mail server (outgoing, SMTP) | `mail.appmizan.org` (the outgoing server from Connect Devices) |
| Port | `465` |
| Security | SSL (port 465) |
| Mailbox (username) | `noreply@appmizan.org` (the full address) |
| Mailbox password | the mailbox password (it is never shown again; leave the box empty later to keep it) |
| From | leave empty |
| Send to | your organizational e-mail (several: separate with commas) |

Click **Save and send a test e-mail** and check that inbox, and its spam folder the first time.

## If the test fails

- *certificate* / *SSL* error: use the server name that Connect Devices shows under Secure SSL/TLS
  (it can be the host's own name, such as `server123.hostname.com`), not `mail.appmizan.org`.
- *Authentication failed*: the username must be the full address; reset the mailbox password in cPanel
  and type it again.
- Port 465 blocked: choose **STARTTLS (port 587)** and port `587`.
- Mail lands in spam: in cPanel → **Email Deliverability**, click **Repair** for appmizan.org (SPF/DKIM).

## E-mail code for businesses that register

With the mail server and mailbox filled in, *Businesses that register must confirm their e-mail with a
6-digit code* is on by default. A business that registers types the code from its e-mail; then it is
**active at once** (free trial starts) and you get the e-mail. Registrations never confirmed are removed
after a day. To approve each one yourself instead, tick *Each registration waits for my approval* in
Platform → Settings (Price, trial and limits).
