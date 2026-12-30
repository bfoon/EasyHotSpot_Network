from celery import shared_task


@shared_task
def make_film(job):
    """A film of the Studio: its pictures and sound become an MP4, GIF or WebM."""
    from .films import encode
    encode(job)


@shared_task
def film_idea(job):
    """Easy writes the scenes of a film from a sentence (the AI queue: a model on the box needs its time)."""
    from .films import write_idea
    write_idea(job)
