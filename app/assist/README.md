# Help from a reading service

A machine proposes. A person decides, and the usual rules still hold. Without a service every task goes on by hand.

`gateway.py` is the only door to a service. It gives a picture, some facts or a question, and gets text back. It has no tool, no database and no way to act. `Settings.assist` is `off` by default. `stand_in` is for tests and demonstrations only: it reads an answer that was hidden in a made-up picture, and it is refused outside `local_demo`. `gemini.py` connects the free tier of Gemini to the demonstration, for marked pictures and counts only. `Settings` refuses it anywhere else, because people at Google may read what it gets and its terms rule out clinical use. **No service is connected for real work yet.**

| Part | What it does | What it can never do |
| --- | --- | --- |
| `photos` | Proposes the serial of a label, the value of a meter or the facts of a bill. A person confirms or corrects each one. | Record a use, a reading or an expense. A confirmed serial counts as typed by hand, never as scanned. |
| `bot` | Takes label photos from enrolled phones, at most five in one hour for each phone. The database holds the limit. | Take a photo from a group, an unknown number or an ended phone. |
| `briefing` | Drafts a short text about one weekly report. Each sentence names its facts, and a guess is marked. A text with a figure that is not in its facts is thrown away. | Change the report or its PDF. Others see a text only after a manager approved it. |
| `questions` | Matches a question to one of four approved ones, and answers from the usual lists. | Write a query, or show a place or a list that the person may not see. |
| `camera` | Compares pictures of a display with the readings by hand. | Create a reading, or lift a hold. |

## Setup

- Apply migrations 0041 to 0043.
- Give the application role `SELECT, INSERT` on `extraction`, `extraction_review`, `bot_phone`, `bot_message`, `briefing`, `briefing_decision` and `camera_image`, and `UPDATE (ended_at, ended_by)` on `bot_phone`.
- List the cameras of the trial in `cameras`: `name`, `operator_id`, `site_id`, `entity_id`, `meter_id`, and if needed `every_minutes`, `fresh_minutes` and `sure`. The camera has to crop its picture to the display before it sends it.

## Measuring a service

`python -m tools.assist PACK --split tuning` compares a service with made-up pictures, also of stock counts and supplier documents, which no screen offers. It counts wrong, invented and left out values apart, and opens only the split that you name. Results on made-up pictures say nothing about real ones.

## Known gaps

- Nothing is connected to WhatsApp. `POST /api/v1/bot/messages` takes what a connector would send. `bot/webhook.py` checks the signature of a delivery in WhatsApp's own form and names its messages. It is tested with made-up deliveries only, and no route uses it. The official page does not say how a message from a group is marked, so check `group_id` before a real connection.
- A camera needs an account of its own. The crop on the camera is not checked here.
