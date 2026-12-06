# AI log

> TEMPLATE: replace this with what really happened to you. The task asks for at least three places where
> the AI was wrong or you changed what it gave you, and how you noticed. Keep only entries you can explain.

## Tools used
- Claude (chat): planned the structure, wrote the first version of the code, tests and docs.
- _(add any other tool: Copilot, Cursor, ...)_

## Where the AI was wrong, or I changed it
Candidates from this build. Keep an entry only if you saw it yourself, and write it in your own words.

1. **Matching repeat applicants by email.** The first idea was "same email = same person". Looking at the data, two
   children (Kiran and Divya Kulkarni) share one family email, so they would have been merged. Changed to name + date of
   birth. Noticed by listing applications that share an email.
2. **Spanish text treated as English.** The English-word list used to detect other languages contained "me", which is also
   a Spanish word, so sample S30 was not flagged. Noticed from the eval (needs_review recall below 100%). Removed "me".
3. **Timezone data on Windows.** `zoneinfo` needs the `tzdata` package on Windows; without it every non-UTC timezone fails.
   Added `tzdata` to `requirements.txt`.
4. **Offline tags look better than they are.** The keyword lists were tuned using the 30 labelled samples, so a near-perfect
   eval score proves little. Sample S12 still differs ("repair" tag for radios). Said so in DESIGN.md.
5. _(add your own: a model reply you had to fix, a prompt you rewrote, a bug the AI introduced, ...)_
