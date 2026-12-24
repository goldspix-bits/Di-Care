# Names

`GET /api/v1/names` gives the names of the people who work at a place now, and of its stations, loops, meters and machines. The screens show these names in place of the internal numbers, and offer them where somebody chooses an owner, a meter or a machine. Without a name, the number stays.

- A person's name comes from the approved request for access. For somebody who was set up in another way, enter `display_name` in `principal`.
- Whoever installs the stations and meters enters their names in `asset_name`, with the same database login.
- Everybody who works at a place sees the names of the others there, and of no other place.

Setup: apply 0044. Give the application login `SELECT` on `asset_name` and `EXECUTE` on `colleagues()`. Without these rights the screens work as before, with numbers.
