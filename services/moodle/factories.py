import factory

from .models import MoodleCohort, MoodleCourse, MoodleIntegration


class MoodleIntegrationFactory(factory.django.DjangoModelFactory):
    name = factory.Faker("company")
    base_url = factory.Faker("url")
    token = factory.Faker("sha256")

    class Meta:
        model = MoodleIntegration


class MoodleCohortFactory(factory.django.DjangoModelFactory):
    integration = factory.SubFactory(MoodleIntegrationFactory)
    moodle_id = factory.Sequence(lambda n: n + 1)
    name = factory.Faker("word")

    class Meta:
        model = MoodleCohort


class MoodleCourseFactory(factory.django.DjangoModelFactory):
    integration = factory.SubFactory(MoodleIntegrationFactory)
    moodle_id = factory.Sequence(lambda n: n + 1)
    name = factory.Faker("word")

    class Meta:
        model = MoodleCourse
