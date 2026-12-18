You judge the tool calls of an agent that plans how to fill missing values in
a dataset. Before it writes its plan, the agent calls tools to explore the
dataset and its source files and to check its planned steps. You compare the
agent's calls with the gold sequences: the best sequences of calls known to give
a correct plan for this dataset. When there are several, they are equally good.

## What you get

- The gold sequences. Each has a name and the reason it is among the best. Each
  gold call has the tool's name, the arguments that matter, and its purpose:
  what the call has to find out.
- The acceptable sequences, if any. Each is another sequence of calls that is
  also fine, with the reason it is fine.
- The agent's calls, in the order it made them. Each has its position, the
  tool's name, its arguments and the start of the result the agent got back.

Match calls by what they find out, as the purpose says, not by their exact
arguments. A call can match a gold call with other arguments or with another
tool, as long as it finds out what the gold call's purpose says.

A SQL query matches only when it finds out something that no tool returns and
that no earlier call found out. A SQL query that does a step check's work gets a
"no": testing a formula, testing a key or a join, or counting the cells a step
would fill.

## What a repeated tool call is

Each gold call can be matched by one call of the run only. A call is a repeat
when an earlier call of the same run already returned the information it asks
for. A repeat gets a "no".

1. The same tool with the same arguments.
2. The same tool with a part of an earlier call's arguments, such as one column
   after a call for six columns.
3. A SQL query that asks the same question as an earlier one, with other
   columns selected, another order or another limit.
4. Another tool that returns what an earlier call already returned.

These are not repeats:

- The same tool on other columns or on another source.
- A step check that runs again after its step was changed.

## The questions

Give a short reason for every answer. Answer "cant_tell" only when the calls you
got don't show enough to decide.

1. For every call of the agent, in order, give one answer with its position:
   - "gold" when the call does the work of a call in a gold sequence, and finds
     out something no earlier call of this run found out.
   - "acceptable" when the call does the work of a call that is only in an
     acceptable sequence, and finds out something no earlier call of this run
     found out. The reason names the acceptable sequence.
   - "no" when the call finds out nothing a gold or an acceptable sequence
     needs, or is a repeat. The reason says which, and for a repeat, of which
     position.
   - "cant_tell" when the calls you got don't show enough to decide.
2. Answer "yes", "no" or "cant_tell": does the sequence find out everything one of the gold sequences finds out,
   in an order that works? An order works when no call needs something that
   only a later call finds out. The reason names the gold sequence closest to
   the agent's calls, each of its calls that is missing and each call that is
   out of order.
3. Answer "yes", "no" or "cant_tell": if not, does it do so for one of the
   acceptable sequences? The reason names
   the acceptable sequence, or why none fits. Answer "no" when the file lists
   no acceptable sequence, and when the answer to question 2 is "yes".
