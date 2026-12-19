# Firestore rules tests

Checks `../firestore.rules` in the Firestore emulator (needs Java 11+):

    npm install
    npm test

It proves, among 25 checks, that an anonymous or signed-in browser cannot read claims or payments,
that nobody can set their own `role`, and that farmers see only their own farms and policies.
