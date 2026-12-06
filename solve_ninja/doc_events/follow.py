# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt

import frappe
from frappe.utils import cint


def after_insert(doc, method=None):
	_adjust_follow_counts(doc.target_user, doc.source_user, delta=1)


def on_trash(doc, method=None):
	_adjust_follow_counts(doc.target_user, doc.source_user, delta=-1)


def _adjust_follow_counts(target_user, source_user, delta):
	"""Atomically bump counters on Ninja Profile. Skip if a profile is missing."""
	if delta == 0:
		return

	if target_user and frappe.db.exists("Ninja Profile", target_user):
		_atomic_count_update(target_user, "followers_count", delta)

	if source_user and frappe.db.exists("Ninja Profile", source_user):
		_atomic_count_update(source_user, "following_count", delta)


def _atomic_count_update(profile_name, fieldname, delta):
	"""UPDATE count with floor at 0 for decrements."""
	if delta > 0:
		frappe.db.sql(
			f"""
			UPDATE `tabNinja Profile`
			SET `{fieldname}` = IFNULL(`{fieldname}`, 0) + %s
			WHERE name = %s
			""",
			(delta, profile_name),
		)
	else:
		frappe.db.sql(
			f"""
			UPDATE `tabNinja Profile`
			SET `{fieldname}` = GREATEST(IFNULL(`{fieldname}`, 0) + %s, 0)
			WHERE name = %s
			""",
			(delta, profile_name),
		)


def get_follow_counts(user):
	"""Return cached followers/following counts for a user's Ninja Profile."""
	if not user or not frappe.db.exists("Ninja Profile", user):
		return {"followers_count": 0, "following_count": 0}

	row = frappe.db.get_value(
		"Ninja Profile",
		user,
		["followers_count", "following_count"],
		as_dict=True,
	) or {}
	return {
		"followers_count": cint(row.get("followers_count")),
		"following_count": cint(row.get("following_count")),
	}


def recount_user_follow_counts(user):
	"""Recompute and write follow counters for one user from the Follow table."""
	if not user or not frappe.db.exists("Ninja Profile", user):
		return get_follow_counts(user)

	followers = frappe.db.count("Follow", {"target_user": user})
	following = frappe.db.count("Follow", {"source_user": user})
	frappe.db.set_value(
		"Ninja Profile",
		user,
		{
			"followers_count": followers,
			"following_count": following,
		},
		update_modified=False,
	)
	return {"followers_count": followers, "following_count": following}


def recount_all_follow_counts():
	"""Daily job: recompute followers_count / following_count for every Ninja Profile."""
	follower_rows = frappe.db.sql(
		"""
		SELECT target_user AS user, COUNT(*) AS cnt
		FROM `tabFollow`
		GROUP BY target_user
		""",
		as_dict=True,
	)
	following_rows = frappe.db.sql(
		"""
		SELECT source_user AS user, COUNT(*) AS cnt
		FROM `tabFollow`
		GROUP BY source_user
		""",
		as_dict=True,
	)

	followers_map = {row.user: cint(row.cnt) for row in follower_rows}
	following_map = {row.user: cint(row.cnt) for row in following_rows}

	profiles = frappe.get_all("Ninja Profile", pluck="name")
	for profile_name in profiles:
		try:
			frappe.db.set_value(
				"Ninja Profile",
				profile_name,
				{
					"followers_count": followers_map.get(profile_name, 0),
					"following_count": following_map.get(profile_name, 0),
				},
				update_modified=False,
			)
		except Exception:
			frappe.log_error(
				title=f"Follow recount failed for {profile_name}",
				message=frappe.get_traceback(),
			)

	frappe.db.commit()


def delete_follows_for_user(user):
	"""
	Remove all Follow rows involving user and recount peers.
	Uses db.delete (no per-row hooks); peers are recounted explicitly.
	"""
	if not user:
		return

	peers = set(
		frappe.get_all("Follow", filters={"target_user": user}, pluck="source_user")
		+ frappe.get_all("Follow", filters={"source_user": user}, pluck="target_user")
	)
	peers.discard(user)

	frappe.db.delete("Follow", {"source_user": user})
	frappe.db.delete("Follow", {"target_user": user})

	for peer in peers:
		try:
			recount_user_follow_counts(peer)
		except Exception:
			frappe.log_error(
				title=f"Follow peer recount failed for {peer}",
				message=frappe.get_traceback(),
			)


def merge_follows(source_user, target_user):
	"""
	Move Follow edges from source_user onto target_user.
	Skips self-follows and existing pairs. Recreates rows then recounts affected users.
	"""
	if not source_user or not target_user or source_user == target_user:
		return

	# Pairs that should exist after merge: (follower, followed)
	desired = set()

	for row in frappe.get_all(
		"Follow",
		filters={"source_user": source_user},
		fields=["target_user"],
	):
		followed = row.target_user
		if followed and followed != target_user:
			desired.add((target_user, followed))

	for row in frappe.get_all(
		"Follow",
		filters={"target_user": source_user},
		fields=["source_user"],
	):
		follower = row.source_user
		if follower and follower != target_user:
			desired.add((follower, target_user))

	# Also keep target's existing edges in the peer set for recount
	peers = {target_user, source_user}
	for follower, followed in desired:
		peers.add(follower)
		peers.add(followed)

	for row in frappe.get_all(
		"Follow",
		filters={"source_user": target_user},
		fields=["target_user"],
	):
		peers.add(row.target_user)
	for row in frappe.get_all(
		"Follow",
		filters={"target_user": target_user},
		fields=["source_user"],
	):
		peers.add(row.source_user)

	frappe.db.delete("Follow", {"source_user": source_user})
	frappe.db.delete("Follow", {"target_user": source_user})

	for follower, followed in desired:
		if frappe.db.exists("Follow", {"source_user": follower, "target_user": followed}):
			continue
		name = f"{follower}-{followed}"
		if len(name) > 140:
			continue
		frappe.db.sql(
			"""
			INSERT INTO `tabFollow`
				(name, source_user, target_user, creation, modified, owner, modified_by)
			VALUES (%s, %s, %s, %s, %s, %s, %s)
			""",
			(
				name,
				follower,
				followed,
				frappe.utils.now(),
				frappe.utils.now(),
				frappe.session.user,
				frappe.session.user,
			),
		)

	for peer in peers:
		try:
			recount_user_follow_counts(peer)
		except Exception:
			frappe.log_error(
				title=f"Follow merge recount failed for {peer}",
				message=frappe.get_traceback(),
			)
