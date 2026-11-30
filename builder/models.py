"""Explicit, admin-editable builder fitment. Not a rules engine.

Prices stay on Product and ProductOption. A choice only points at those
records. Unpublished families and choices are omitted from the catalogue.
"""

from django.db import models

from cart.models import Cart, CartItem, GuestSession
from store.models import Product


class VehicleFamily(models.Model):
    slug = models.SlugField(max_length=80, unique=True)
    name = models.CharField(max_length=120)
    make = models.CharField(max_length=100)
    model = models.CharField(max_length=100)
    year_from = models.PositiveIntegerField()
    year_to = models.PositiveIntegerField()
    published = models.BooleanField(default=False)
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("display_order", "id")
        verbose_name_plural = "vehicle families"

    def __str__(self):
        return self.name


class VehicleWheelbase(models.Model):
    family = models.ForeignKey(
        VehicleFamily,
        on_delete=models.CASCADE,
        related_name="wheelbases",
    )
    code = models.SlugField(max_length=20)
    label = models.CharField(max_length=50)
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("display_order", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("family", "code"),
                name="builder_wheelbase_family_code_uniq",
            ),
        ]

    def __str__(self):
        return f"{self.family} {self.label}"


class VehicleRoofVariant(models.Model):
    """Optional. A family with no rows does not ask the builder for a roof."""

    family = models.ForeignKey(
        VehicleFamily,
        on_delete=models.CASCADE,
        related_name="roof_variants",
    )
    slug = models.SlugField(max_length=40)
    label = models.CharField(max_length=80)
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("display_order", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("family", "slug"),
                name="builder_roof_family_slug_uniq",
            ),
        ]

    def __str__(self):
        return f"{self.family} {self.label}"


class BuilderChoice(models.Model):
    ROOF = "roof"
    LEFT_REAR_DOOR = "left_rear_door"
    RIGHT_REAR_DOOR = "right_rear_door"
    STEPS = "steps"
    SIDE_LADDER = "side_ladder"
    MOUNTING_AREAS = [
        (ROOF, "Roof"),
        (LEFT_REAR_DOOR, "Left rear door"),
        (RIGHT_REAR_DOOR, "Right rear door"),
        (STEPS, "Steps"),
        (SIDE_LADDER, "Side ladder"),
    ]

    family = models.ForeignKey(
        VehicleFamily,
        on_delete=models.CASCADE,
        related_name="choices",
    )
    slug = models.SlugField(max_length=80, unique=True)
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="builder_choices",
    )
    mounting_area = models.CharField(max_length=32, choices=MOUNTING_AREAS)
    illustration_key = models.SlugField(max_length=80)
    published = models.BooleanField(default=False)
    wheelbases = models.ManyToManyField(VehicleWheelbase, related_name="choices")
    roof_variants = models.ManyToManyField(
        VehicleRoofVariant,
        blank=True,
        related_name="choices",
    )
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("display_order", "id")

    def __str__(self):
        return self.slug


class BuilderPrerequisite(models.Model):
    """One required alternative for a choice.

    Rows that share ``group`` are alternatives: one of them is enough.
    Every distinct group must be satisfied. The Sprinter side ladder uses
    a rack group and a steps group, so both are required.
    """

    choice = models.ForeignKey(
        BuilderChoice,
        on_delete=models.CASCADE,
        related_name="prerequisites",
    )
    required_choice = models.ForeignKey(
        BuilderChoice,
        on_delete=models.CASCADE,
        related_name="required_by",
    )
    group = models.SlugField(max_length=40)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("choice", "required_choice"),
                name="builder_prerequisite_choice_uniq",
            ),
        ]

    def __str__(self):
        return f"{self.choice} needs {self.required_choice}"


class BuilderExclusion(models.Model):
    """An extra pair that cannot be selected together.

    Choices in the same mounting area are already exclusive. This row is
    for a pair that crosses areas.
    """

    choice = models.ForeignKey(
        BuilderChoice,
        on_delete=models.CASCADE,
        related_name="exclusions",
    )
    other_choice = models.ForeignKey(
        BuilderChoice,
        on_delete=models.CASCADE,
        related_name="excluded_by",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("choice", "other_choice"),
                name="builder_exclusion_pair_uniq",
            ),
        ]

    def __str__(self):
        return f"{self.choice} excludes {self.other_choice}"


class CartFitting(models.Model):
    """The one vehicle this basket is being built for. Absent on ordinary carts."""

    cart = models.OneToOneField(
        Cart,
        on_delete=models.CASCADE,
        related_name="fitting",
    )
    family = models.ForeignKey(VehicleFamily, on_delete=models.PROTECT)
    wheelbase = models.ForeignKey(VehicleWheelbase, on_delete=models.PROTECT)
    roof_variant = models.ForeignKey(
        VehicleRoofVariant,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
    )

    def __str__(self):
        return f"{self.family} {self.wheelbase}"


class CartItemBuild(models.Model):
    """Marks a basket line that was added as a builder choice."""

    cart_item = models.OneToOneField(
        CartItem,
        on_delete=models.CASCADE,
        related_name="build_selection",
    )
    choice = models.ForeignKey(BuilderChoice, on_delete=models.PROTECT)

    def __str__(self):
        return self.choice.slug


class BuildAdditionAttempt(models.Model):
    """One guest's recorded add-build. A replay returns this outcome."""

    guest_session = models.ForeignKey(
        GuestSession,
        on_delete=models.PROTECT,
        related_name="build_addition_attempts",
    )
    idempotency_key = models.CharField(max_length=80)
    request_hash = models.CharField(max_length=64, editable=False)
    outcome = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("guest_session", "idempotency_key"),
                name="build_addition_guest_key_uniq",
            ),
        ]
