# Job Watcher

Emails you when new software, web, QA, data and IT internships are posted (US and remote).
The interface is at <http://127.0.0.1:8765>, on this Mac only.

![The Job Watcher page: a searchable list of internships with role tags and filters](docs/screenshot.png)

## Set up
1. Run `./install.sh`. It starts now and at every login.
2. Open the interface, go to **Settings**, and fill in the sender, recipient and app password.
   For Gmail, turn on 2-Step Verification, then create an app password at
   <https://myaccount.google.com/apppasswords>. School accounts often block these.
3. Click **Send test email**.

Jobs already open at setup appear in the interface but are not emailed. After that, each check
sends one email with everything new, or none.

## Where jobs come from
- Two GitHub internship lists: SimplifyJobs and vanshb03
- Company job boards on Greenhouse, Lever and Ashby; add or remove companies in **Settings**

It does not cover LinkedIn, Indeed or Handshake. Use their own job alerts for those.

## Good to know
- Checks pause while the Mac sleeps and catch up when it wakes.
- Jobs posted more than 14 days before they are found are shown but not emailed.
- The two lists are for the 2027 season. For the next one, change the addresses under `lists` in
  `config.json` (created the first time you save a setting).
- The password is in Keychain under `jobwatcher-smtp`. Problems are logged to `data/log.txt`.
- Title and location rules are in `jobwatcher/matching.py`. After editing code, run `./install.sh` again.

## Commands
- Stop and remove from login: `./uninstall.sh`
- Tests: `/usr/bin/python3 -W ignore -m unittest tests.test_jobwatcher`

## License
[MIT](LICENSE)
