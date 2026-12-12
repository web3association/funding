---
description: >-
  Why funding data should be stored separately for each step but linked
  together, and how that helps usability, scaling, maintenance and reuse.
---

# Storing funding data

<figure><img src="../../.gitbook/assets/funding-process-data-handling-title.png" alt=""><figcaption></figcaption></figure>

The funding process has four steps: knowledge, priorities, ideas and contributors. Each pair of neighbouring steps has a many-to-many relationship:

* **Knowledge and priorities.** Many pieces of knowledge can support many different priorities.
* **Priorities and ideas.** Each priority can have many ideas that could address it, and each idea can address many priorities.
* **Ideas and contributors.** Many contributors can work on many different ideas.

In relational databases, normalisation organises data to minimise redundancy and dependency. Its principles apply to funding data, because these many-to-many relationships can produce a lot of duplicated data, and a funding process may have to store and use ever more data across its systems.

<br>

## Separate but linked data

Storing each step's data separately, while letting it refer to data from the other steps, makes a funding system more usable, scalable, maintainable and composable.

<br>

**Usability**

With separate but linked data, a voter reviewing an idea can see every priority it addresses and every contributor working on it, and easily find other ideas tackling the same priorities and other ideas the same contributors are working on. All of this helps voters make more informed decisions. If everything were bundled together, duplication would make related information much harder to find. Storing and verifying each step's data separately also lets contributors submit information about any step straight away. A contributor could submit information about themselves so that everyone can see their skills, background and interests at once, speeding up matching between new contributors and emerging teams. Another could submit a priority the moment they believe it matters. The community can then consider and respond to the information sooner.

<br>

**Scalability**

Letting data be referred to from other steps reduces duplication, which lowers the cost of storing funding data as the process grows. Without links, it becomes harder to find related data, such as which ideas share a priority, and if priorities are stored as copies written in different ways, spotting overlaps becomes increasingly difficult. Normalised data can be slower to read. If faster reads are needed, the normalised data can serve as the source of truth, with caches or denormalised copies built on top for the uses that need speed.

<br>

**Maintainability**

Inconsistent data makes a system harder to maintain as it grows. If priorities and ideas were stored together, duplicated priorities would multiply over time, and new information about a priority could mean updating every idea that includes a version of it. Kept in one place, a priority can be shared by many ideas and updated once. Because people document priorities and ideas in different ways, automating those updates would be hard, and even partly automated it would cost far more than maintaining one shared priority. The faster important information can be updated, the faster a community can respond to it.

<br>

**Composability**

How data is stored and linked affects how easily it can be used. Independently stored data can still be combined into new sets, such as a proposal that brings together priorities, ideas and contributors for voters to decide on, and the same data can be reused in other proposals. A new idea, for example, can refer to existing priorities and contributors, so that only the idea's own information needs storing. The same priorities and contributors can then be referred to by any future idea.
