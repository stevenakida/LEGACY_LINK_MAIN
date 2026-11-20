"""Home feed is newest-first. annotate(Count) turns the feed query into a GROUP BY
query, where Django ignores Meta.ordering, so the order must be explicit."""
from datetime import timedelta

from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import User
from connections.models import Connection
from posts.models import Post, PostLike
from posts.views import get_feed_for_user

FAST_HASH = override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])


@FAST_HASH
class FeedIsNewestFirstTests(TestCase):
    def setUp(self):
        self.me = User.objects.create_user(phone_or_email='+255744630001', password='x', full_name='Feed Viewer')
        self.friend = User.objects.create_user(phone_or_email='+255744630002', password='x', full_name='Feed Friend')
        Connection.objects.create(requester=self.me, receiver=self.friend, status='accepted')

    def _post(self, body, hours_ago, author=None):
        p = Post.objects.create(author=author or self.friend, body=body, audience='connections')
        Post.objects.filter(pk=p.pk).update(created_at=timezone.now() - timedelta(hours=hours_ago))
        return p

    def test_feed_is_newest_first_whatever_order_the_rows_were_created_in(self):
        # Created out of chronological order on purpose.
        self._post('middle', 20)
        self._post('newest', 1)
        self._post('oldest', 90)
        self._post('second newest', 5)
        bodies = [p.body for p in get_feed_for_user(self.me)]
        self.assertEqual(bodies, ['newest', 'second newest', 'middle', 'oldest'])

    def test_likes_and_comments_do_not_change_the_order(self):
        old = self._post('old but popular', 48)
        self._post('new and quiet', 2)
        PostLike.objects.create(post=old, user=self.me)
        PostLike.objects.create(post=old, user=self.friend)
        bodies = [p.body for p in get_feed_for_user(self.me)]
        self.assertEqual(bodies, ['new and quiet', 'old but popular'])

    def test_own_posts_are_ordered_with_everyone_elses(self):
        self._post('friend newest', 1)
        self._post('my older post', 30, author=self.me)
        self._post('friend oldest', 60)
        bodies = [p.body for p in get_feed_for_user(self.me)]
        self.assertEqual(bodies, ['friend newest', 'my older post', 'friend oldest'])
