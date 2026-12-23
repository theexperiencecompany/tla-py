# Bugs in GAIA

[GAIA](https://github.com/theexperiencecompany/gaia) is an open-source assistant made by the team behind tla-py. It is a
real service with a Postgres database, Redis and background jobs. tla-py found the 31 bugs below in it. All of them are fixed.

Each one was reproduced on GAIA's own code before it was fixed, and most have a test that failed until then. We list a
bug here only after its fix is merged. For bugs in Python libraries, see [Bugs found](bugs/index.md).

| Part of GAIA | Bugs |
|---|---|
| [Reminders and workflows](#reminders-and-workflows) | 3 |
| [Calendar](#calendar) | 2 |
| [Email](#email) | 6 |
| [Sign-in, pairing and access](#sign-in-pairing-and-access) | 6 |
| [Shared links](#shared-links) | 4 |
| [Onboarding](#onboarding) | 2 |
| [Chat apps](#chat-apps) | 2 |
| [Data clean-up](#data-clean-up) | 2 |
| [Saving and sharing data](#saving-and-sharing-data) | 4 |

## Reminders and workflows

| Bug | Fix |
|---|---|
| A reminder without an end date stopped 180 days after it was made, so a yearly one fired once. | [#2495](https://github.com/theexperiencecompany/gaia/pull/2495) |
| When a batch of trigger events failed to run, its events were already deleted. A digest of up to 50 emails could vanish. | [#2495](https://github.com/theexperiencecompany/gaia/pull/2495) |
| Editing a workflow that starts from an app event removed its live trigger, so it never started again. | [#2495](https://github.com/theexperiencecompany/gaia/pull/2495) |

## Calendar

| Bug | Fix |
|---|---|
| Editing a calendar event replaced it whole, which removed its guests, location and call link. | [#2500](https://github.com/theexperiencecompany/gaia/pull/2500) |
| A calendar with more events than fit on one page was reported as complete. | [#2500](https://github.com/theexperiencecompany/gaia/pull/2500) |

## Email

| Bug | Fix |
|---|---|
| Emails with parts nested inside other parts read as empty. | [#2500](https://github.com/theexperiencecompany/gaia/pull/2500) |
| An email with Windows line endings and a disclaimer lost its whole body. | [#2500](https://github.com/theexperiencecompany/gaia/pull/2500) |
| The mail assistant was given only the first section of the user's profile. | [#2500](https://github.com/theexperiencecompany/gaia/pull/2500) |
| GAIA's own emails were not skipped in the daily mail check, and raised an error in quiet hours. | [#2500](https://github.com/theexperiencecompany/gaia/pull/2500) |
| Cleaning tracking codes from a link also removed its page anchor and closing brackets. | [#2500](https://github.com/theexperiencecompany/gaia/pull/2500) |
| Cleaning an email's text twice gave a different result from cleaning it once. | [#2500](https://github.com/theexperiencecompany/gaia/pull/2500) |

## Sign-in, pairing and access

| Bug | Fix |
|---|---|
| Two sign-in callbacks at the same moment could both use one single-use code. | [#2486](https://github.com/theexperiencecompany/gaia/pull/2486) |
| Two requests at the same moment could both collect the key for one paired device. | [#2486](https://github.com/theexperiencecompany/gaia/pull/2486) |
| Two approvals of one pairing code at the same moment made two devices. | [#2486](https://github.com/theexperiencecompany/gaia/pull/2486) |
| Two password changes at the same moment both succeeded, and one was silently lost. | [#2539](https://github.com/theexperiencecompany/gaia/pull/2539) |
| A webhook was accepted with a signature made from an empty secret. | [#2486](https://github.com/theexperiencecompany/gaia/pull/2486) |
| A non-ASCII character in a sandbox token gave a server error instead of a refusal. | [#2486](https://github.com/theexperiencecompany/gaia/pull/2486) |

## Shared links

| Bug | Fix |
|---|---|
| Four of the routes that take a shared link's code did not count wrong guesses. | [#2539](https://github.com/theexperiencecompany/gaia/pull/2539) |
| A suspended or expired link was still offered as if it worked. | [#2539](https://github.com/theexperiencecompany/gaia/pull/2539) |
| A reported link was never reviewed when the last person to report it was a trusted account. | [#2539](https://github.com/theexperiencecompany/gaia/pull/2539) |
| A non-ASCII signature on a shared file's address gave a server error instead of a refusal. | [#2486](https://github.com/theexperiencecompany/gaia/pull/2486) |

## Onboarding

| Bug | Fix |
|---|---|
| Saving some onboarding answers erased the ones that were not sent. | [#2539](https://github.com/theexperiencecompany/gaia/pull/2539) |
| Typing only punctuation in an onboarding answer crashed the first message. | [#2539](https://github.com/theexperiencecompany/gaia/pull/2539) |

## Chat apps

| Bug | Fix |
|---|---|
| An iMessage number that could not be given back lost its only record, so it stayed in use for good. | [#2542](https://github.com/theexperiencecompany/gaia/pull/2542) |
| A photo caption that started with a very long word went over the length limit. | [#2542](https://github.com/theexperiencecompany/gaia/pull/2542) |

## Data clean-up

| Bug | Fix |
|---|---|
| Deleting an account left its chat sign-in cached for up to 10 minutes. | [#2539](https://github.com/theexperiencecompany/gaia/pull/2539) |
| One table that could not be cleaned stopped the clean-up of every table after it. | [#2539](https://github.com/theexperiencecompany/gaia/pull/2539) |

## Saving and sharing data

These four are in code that every part of GAIA uses. We noticed them while writing the models, and the models now fail
if any of them comes back.

| Bug | Fix |
|---|---|
| A save that failed halfway could still report success, though the database had kept none of it. | [#2568](https://github.com/theexperiencecompany/gaia/pull/2568) |
| When one of several steps in a save failed, a step still running saved its own half. | [#2568](https://github.com/theexperiencecompany/gaia/pull/2568) |
| Of two saves close together, the older could stay in the cache for a day, so the newer change looked undone. | [#2570](https://github.com/theexperiencecompany/gaia/pull/2570) |
| A server that lost its Redis connection for a moment never applied the settings changed meanwhile. | [#2571](https://github.com/theexperiencecompany/gaia/pull/2571) |
